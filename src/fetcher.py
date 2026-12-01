from __future__ import annotations

import logging
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)


def _parse_int(text: str | None) -> int:
    if not text:
        return 0
    cleaned = re.sub(r"[^\d]", "", text)
    return int(cleaned) if cleaned else 0


def _clean_readme(raw_text: str, max_chars: int = 3500) -> str:
    """清理 README 中的徽章、图片与多余空白，保留核心功能介绍。"""
    if not raw_text:
        return ""
    text = raw_text
    # 移除 HTML 注释
    text = re.sub(r"<!--.*?-->", "", text, flags=re.DOTALL)
    # 移除 Markdown 徽章链接 [![...](...)](...)
    text = re.sub(r"\[!\[[^\]]*\]\([^)]*\)\]\([^)]*\)", "", text)
    # 移除普通 Markdown 图片 ![...](...)
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
    # 移除常见纯视觉 HTML 标签（img, picture, source, svg, video, br, hr）
    text = re.sub(r"<(img|picture|source|svg|video|br|hr)[^>]*>", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"</?(div|p|span|a|center|align|table|tr|td|th|thead|tbody)[^>]*>", " ", text, flags=re.IGNORECASE)
    # 压缩多余空行和空格
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = text.strip()
    if len(text) > max_chars:
        text = text[:max_chars].rstrip() + "\n...(truncated)"
    return text


class GitHubFetcher:
    """抓取 GitHub Trending（日/周/月）、Search API 黑马新项目及 README 摘要。"""

    def __init__(self, timeout: int = 20, github_token: str | None = None) -> None:
        self.timeout = timeout
        self.github_token = (github_token or os.getenv("GITHUB_TOKEN", "")).strip()
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENT})

    def _api_headers(self, accept: str = "application/vnd.github+json") -> dict[str, str]:
        headers = {
            "Accept": accept,
            "User-Agent": USER_AGENT,
        }
        if self.github_token:
            headers["Authorization"] = f"Bearer {self.github_token}"
        return headers

    def fetch_trending(
        self,
        since: str = "daily",
        language: str = "",
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """解析 github.com/trending 页面。since 可选 daily / weekly / monthly。"""
        lang_path = f"/{language.strip().lower()}" if language.strip() else ""
        url = f"https://github.com/trending{lang_path}"
        params = {"since": since}

        try:
            resp = self.session.get(url, params=params, timeout=self.timeout)
            resp.raise_for_status()
        except requests.RequestException as exc:
            logger.warning("抓取 GitHub Trending (%s, lang=%s) 失败: %s", since, language or "all", exc)
            return []

        soup = BeautifulSoup(resp.text, "html.parser")
        rows = soup.select("article.Box-row")
        results: list[dict[str, Any]] = []

        for row in rows:
            title_link = row.select_one("h2 a")
            if not title_link:
                continue
            href = (title_link.get("href") or "").strip()
            full_name = href.lstrip("/").strip()
            if "/" not in full_name:
                continue

            desc_el = row.select_one("p")
            description = " ".join(desc_el.get_text(" ", strip=True).split()) if desc_el else ""

            lang_el = row.select_one('[itemprop="programmingLanguage"]')
            repo_lang = lang_el.get_text(strip=True) if lang_el else "Unknown"

            # 星数与 Fork 数通常在底部的 a[href$="/stargazers"] 和 a[href$="/forks"]
            stars_el = row.select_one('a[href$="/stargazers"]')
            forks_el = row.select_one('a[href$="/forks"]')
            stars = _parse_int(stars_el.get_text(strip=True) if stars_el else "")
            forks = _parse_int(forks_el.get_text(strip=True) if forks_el else "")

            # 周期新增星标，如 "1,234 stars today" / "3,456 stars this week"
            period_stars = 0
            for span in row.select("span"):
                txt = span.get_text(" ", strip=True)
                if "star" in txt.lower() and any(ch.isdigit() for ch in txt):
                    period_stars = _parse_int(txt)
                    break

            results.append(
                {
                    "full_name": full_name,
                    "url": f"https://github.com/{full_name}",
                    "description": description,
                    "language": repo_lang,
                    "stars": stars,
                    "forks": forks,
                    "period_stars": period_stars,
                    "period": since,
                    "source": "trending",
                    "is_new_rising": False,
                }
            )
            if len(results) >= limit:
                break

        logger.info("Trending [%s/%s] 抓取成功: %d 条", since, language or "all", len(results))
        return results

    def fetch_search_rising(
        self,
        since: str = "daily",
        languages: list[str] | None = None,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        """通过 GitHub Search API 补充近期新创建的黑马项目。"""
        now = datetime.now(timezone.utc)
        if since == "daily":
            days_back, min_stars = 3, 30
        elif since == "weekly":
            days_back, min_stars = 7, 100
        else:
            days_back, min_stars = 30, 300

        since_date = (now - timedelta(days=days_back)).strftime("%Y-%m-%d")
        query_parts = [f"created:>={since_date}", f"stars:>={min_stars}"]
        if languages and len(languages) == 1:
            query_parts.append(f"language:{languages[0]}")

        params = {
            "q": " ".join(query_parts),
            "sort": "stars",
            "order": "desc",
            "per_page": min(max(limit, 1), 30),
        }

        try:
            resp = self.session.get(
                "https://api.github.com/search/repositories",
                params=params,
                headers=self._api_headers(),
                timeout=self.timeout,
            )
            resp.raise_for_status()
            payload = resp.json()
        except (requests.RequestException, ValueError) as exc:
            logger.warning("GitHub Search API (%s) 补充抓取失败: %s", since, exc)
            return []

        items = payload.get("items") or []
        results: list[dict[str, Any]] = []
        allowed_langs = {lang.strip().lower() for lang in (languages or []) if lang.strip()}

        for item in items:
            repo_lang = item.get("language") or "Unknown"
            if allowed_langs and repo_lang.lower() not in allowed_langs:
                continue
            full_name = item.get("full_name") or ""
            if not full_name:
                continue
            stars = int(item.get("stargazers_count") or 0)
            results.append(
                {
                    "full_name": full_name,
                    "url": item.get("html_url") or f"https://github.com/{full_name}",
                    "description": (item.get("description") or "").strip(),
                    "language": repo_lang,
                    "stars": stars,
                    "forks": int(item.get("forks_count") or 0),
                    # 新创建项目的总星标基本就是该窗口内新增的星标
                    "period_stars": stars,
                    "period": since,
                    "source": "new_rising",
                    "is_new_rising": True,
                    "created_at": item.get("created_at") or "",
                }
            )
            if len(results) >= limit:
                break

        logger.info("Search Rising [%s] 补充抓取: %d 条", since, len(results))
        return results

    def fetch_period_repos(
        self,
        since: str,
        languages: list[str] | None = None,
        trending_limit: int = 20,
        include_search_rising: bool = True,
        search_limit: int = 8,
    ) -> list[dict[str, Any]]:
        """获取指定周期（daily/weekly/monthly）合并去重后的飙升列表。"""
        langs = [lang.strip() for lang in (languages or []) if lang.strip()]
        seen: dict[str, dict[str, Any]] = {}

        if langs:
            per_lang_limit = max(5, trending_limit // len(langs) + 2)
            for lang in langs:
                for repo in self.fetch_trending(since=since, language=lang, limit=per_lang_limit):
                    seen.setdefault(repo["full_name"].lower(), repo)
        else:
            for repo in self.fetch_trending(since=since, language="", limit=trending_limit):
                seen.setdefault(repo["full_name"].lower(), repo)

        if include_search_rising and search_limit > 0:
            for repo in self.fetch_search_rising(since=since, languages=langs, limit=search_limit):
                key = repo["full_name"].lower()
                if key not in seen:
                    seen[key] = repo
                else:
                    # 如果同时在 Trending 和近期新建黑马里，打上黑马标记
                    seen[key]["is_new_rising"] = True

        merged = list(seen.values())
        merged.sort(key=lambda r: (r.get("period_stars", 0), r.get("stars", 0)), reverse=True)
        for idx, repo in enumerate(merged, start=1):
            repo["rank"] = idx
        return merged

    def fetch_readme(self, full_name: str, max_chars: int = 3500) -> str:
        """抓取仓库 README 原文并清洗截断，供大模型理解项目用途。"""
        # 优先走 GitHub API（支持自动识别默认分支与大小写 README 文件名）
        api_url = f"https://api.github.com/repos/{full_name}/readme"
        try:
            resp = self.session.get(
                api_url,
                headers=self._api_headers(accept="application/vnd.github.raw+json"),
                timeout=self.timeout,
            )
            if resp.status_code == 200 and resp.text.strip():
                return _clean_readme(resp.text, max_chars=max_chars)
        except requests.RequestException:
            pass

        # 回退到 raw.githubusercontent.com（无 API 速率限制）
        for branch in ("main", "master"):
            for filename in ("README.md", "readme.md", "README.MD"):
                raw_url = f"https://raw.githubusercontent.com/{full_name}/{branch}/{filename}"
                try:
                    resp = self.session.get(raw_url, timeout=self.timeout)
                    if resp.status_code == 200 and resp.text.strip():
                        return _clean_readme(resp.text, max_chars=max_chars)
                except requests.RequestException:
                    continue
        return ""
