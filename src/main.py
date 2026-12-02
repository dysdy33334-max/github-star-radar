from __future__ import annotations

import argparse
import logging
import os
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

# 确保以 `python src/main.py` 运行时能正确导入同目录模块
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.fetcher import GitHubFetcher
from src.llm_router import MultiModelRouter, load_providers
from src.notifier import WeChatNotifier, build_email_html, build_wechat_markdown
from src.storage import RadarStorage

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("star-radar")

BJT = timezone(timedelta(hours=8))


def load_config(config_path: Path) -> dict[str, Any]:
    if not config_path.exists():
        raise FileNotFoundError(f"找不到配置文件: {config_path}")
    return yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}


def run_radar(
    config_path: Path,
    dry_run: bool = False,
    no_llm: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    load_dotenv(PROJECT_ROOT / ".env")
    cfg = load_config(config_path)

    fetch_cfg = cfg.get("fetch") or {}
    cache_cfg = cfg.get("cache") or {}
    llm_cfg = cfg.get("llm") or {}
    notify_cfg = cfg.get("notify") or {}
    site_cfg = cfg.get("site") or {}

    now_bjt = datetime.now(BJT)
    date_str = now_bjt.strftime("%Y-%m-%d")

    fetcher = GitHubFetcher(timeout=int(fetch_cfg.get("timeout", 20)))
    storage = RadarStorage(
        data_dir=PROJECT_ROOT / "docs" / "data",
        ttl_days=int(cache_cfg.get("ttl_days", 7)),
        history_keep_days=int(cache_cfg.get("history_keep_days", 90)),
    )

    today_history = storage.history_dir / f"{date_str}.json"
    if not force and not dry_run and today_history.exists():
        logger.info("今日（%s）日报已生成并推送过，跳过重复执行（如需强制重跑请加 --force）", date_str)
        return {}

    languages = fetch_cfg.get("languages") or []
    trending_limit = int(fetch_cfg.get("trending_limit", 20))
    include_search = bool(fetch_cfg.get("include_search_rising", True))
    search_limit = int(fetch_cfg.get("search_limit", 8))
    readme_max_chars = int(fetch_cfg.get("readme_max_chars", 3500))

    logger.info("=== 开始抓取 GitHub 飙升项目（%s）===", date_str)
    periods_data: dict[str, list[dict[str, Any]]] = {}
    for period in ("daily", "weekly", "monthly"):
        periods_data[period] = fetcher.fetch_period_repos(
            since=period,
            languages=languages,
            trending_limit=trending_limit,
            include_search_rising=include_search,
            search_limit=search_limit,
        )

    # 按日榜 -> 周榜 -> 月榜优先级去重收集待解读仓库
    unique_repos: dict[str, dict[str, Any]] = {}
    for period in ("daily", "weekly", "monthly"):
        for repo in periods_data[period]:
            key = repo["full_name"].lower()
            if key not in unique_repos:
                unique_repos[key] = repo

    cache = storage.load_cache()
    llm_enabled = bool(llm_cfg.get("enabled", True)) and not no_llm
    providers = load_providers(llm_cfg) if llm_enabled else []
    router = MultiModelRouter(
        providers=providers,
        timeout=int(llm_cfg.get("timeout", 45)),
        circuit_breaker_failures=int(llm_cfg.get("circuit_breaker_failures", 3)),
        request_interval_seconds=float(llm_cfg.get("request_interval_seconds", 2.0)),
        rate_limit_retries=int(llm_cfg.get("rate_limit_retries", 2)),
    )

    if llm_enabled and router.has_providers:
        provider_names = " -> ".join(f"{p.name}({p.model})" for p in providers)
        logger.info("已启用多模型路由（故障自动切换）: %s", provider_names)
    elif llm_enabled:
        logger.warning("未检测到任何可用的大模型 API Key，将自动降级为原始英文简介")
    else:
        logger.info("已禁用大模型解读（--no-llm 或 config.llm.enabled=false）")

    # 筛选未命中缓存的仓库进行解读
    to_summarize: list[dict[str, Any]] = []
    max_per_run = int(llm_cfg.get("max_summarize_per_run", 30))
    for key, repo in unique_repos.items():
        if key not in cache:
            to_summarize.append(repo)

    summaries: dict[str, dict[str, Any]] = {}
    for key in unique_repos:
        if key in cache:
            summaries[key] = cache[key]

    if llm_enabled and router.has_providers and to_summarize:
        batch = to_summarize[:max_per_run]
        batch_size = max(1, int(llm_cfg.get("batch_size", 5)))
        logger.info("待解读新项目 %d 个（本次处理上限 %d，每批合并 %d 个）", len(to_summarize), len(batch), batch_size)

        # 先并发拉取 README（GitHub 拉取不消耗大模型 RPM）
        readmes: dict[str, str] = {}
        with ThreadPoolExecutor(max_workers=6) as readme_pool:
            future_map = {
                readme_pool.submit(fetcher.fetch_readme, item["full_name"], readme_max_chars): item["full_name"].lower()
                for item in batch
            }
            for fut in as_completed(future_map):
                key = future_map[fut]
                try:
                    readmes[key] = fut.result()
                except Exception:  # noqa: BLE001
                    readmes[key] = ""

        # 按批顺序调用大模型（大幅减少请求数，避免 429 限流）
        total_batches = (len(batch) + batch_size - 1) // batch_size
        for b_idx in range(0, len(batch), batch_size):
            chunk = batch[b_idx : b_idx + batch_size]
            logger.info("正在调用 AI 批量解读第 %d/%d 批（%d 个项目）...", b_idx // batch_size + 1, total_batches, len(chunk))
            chunk_items = [(item, readmes.get(item["full_name"].lower(), "")) for item in chunk]
            batch_results = router.summarize_batch(chunk_items)
            now_iso = datetime.now(timezone.utc).isoformat()
            for key, summary in batch_results.items():
                summary["updated_at"] = now_iso
                summaries[key] = summary
                if summary.get("ai_generated"):
                    cache[key] = summary

        storage.save_cache(cache)

    # 将解读挂载回各周期列表（未解读项使用优雅降级）
    for period in ("daily", "weekly", "monthly"):
        for repo in periods_data[period]:
            key = repo["full_name"].lower()
            repo["summary"] = summaries.get(
                key,
                MultiModelRouter._fallback_summary(repo.get("description", ""), reason="未触发 AI 解读"),
            )

    active_providers_used = sorted(
        {
            s.get("provider")
            for s in summaries.values()
            if s.get("ai_generated") and s.get("provider")
        }
    )

    report = {
        "date": date_str,
        "generated_at": now_bjt.isoformat(),
        "site": {
            "title": site_cfg.get("title", "GitHub 星标飙升雷达"),
            "subtitle": site_cfg.get("subtitle", ""),
        },
        "meta": {
            "daily_count": len(periods_data["daily"]),
            "weekly_count": len(periods_data["weekly"]),
            "monthly_count": len(periods_data["monthly"]),
            "unique_count": len(unique_repos),
            "ai_providers_used": active_providers_used,
        },
        "periods": periods_data,
    }

    storage.save_report(date_str, report)
    logger.info("数据已归档至 docs/data/latest.json 与 docs/data/history/%s.json", date_str)

    site_url = os.getenv("SITE_URL", "").strip() or str(site_cfg.get("url") or "").strip()
    daily_top_n = int(notify_cfg.get("daily_top_n", 8))
    period_highlight_n = int(notify_cfg.get("period_highlight_n", 3))
    title, markdown_body = build_wechat_markdown(
        report,
        site_url=site_url,
        daily_top_n=daily_top_n,
        period_highlight_n=period_highlight_n,
    )
    html_body = build_email_html(
        report,
        site_url=site_url,
        daily_top_n=daily_top_n,
        period_highlight_n=period_highlight_n,
    )

    if dry_run:
        logger.info("--dry-run 模式：跳过推送。以下为推送预览前 500 字：\n%s", markdown_body[:500])
    else:
        notifier = WeChatNotifier(timeout=int(fetch_cfg.get("timeout", 20)))
        notifier.send(title, markdown_body, html_content=html_body)

    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="GitHub 星标飙升每日雷达")
    parser.add_argument("--config", type=str, default=str(PROJECT_ROOT / "config.yaml"), help="配置文件路径")
    parser.add_argument("--dry-run", action="store_true", help="仅抓取并生成网页数据，不发送微信推送")
    parser.add_argument("--no-llm", action="store_true", help="跳过大模型调用（快速测试抓取和 UI）")
    parser.add_argument("--force", action="store_true", help="强制重新执行并推送（即使今天已推送过）")
    args = parser.parse_args()

    run_radar(Path(args.config), dry_run=args.dry_run, no_llm=args.no_llm, force=args.force)


if __name__ == "__main__":
    main()
