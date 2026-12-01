from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from dataclasses import dataclass
from typing import Any

import requests

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """你是一位资深开源技术情报分析师。请根据提供的 GitHub 仓库元数据与 README 摘录，用简洁、准确、易懂的中文向开发者解释这个项目。

必须严格返回合法 JSON 对象，不要包含任何额外的说明文字，JSON 字段如下：
{
  "one_liner": "一句话中文定位（不超过38个字，直说它是干什么的）",
  "what_it_does": "2到3句中文，讲清楚它解决什么痛点、核心功能是什么、适合什么人群或场景",
  "highlights": ["核心亮点1（简短）", "核心亮点2（简短）", "核心亮点3（简短）"],
  "tags": ["中文分类标签1", "中文分类标签2"]
}

要求：
1. 禁止空话套话（不要写“功能强大”“值得关注”），要落到具体用途和技术特点。
2. tags 控制在 2~3 个简短中文/常见技术词（如：AI Agent、开发工具、前端框架、本地大模型、效率插件、自动化运维）。
3. 如果 README 缺失，基于仓库名、语言和英文简介合理提炼，不要编造不存在的功能。"""

BATCH_SYSTEM_PROMPT = """你是一位资深开源技术情报分析师。下面会一次性提供多个 GitHub 仓库的元数据与 README 摘录。
请为每一个仓库都生成简洁、准确、易懂的【全中文】解读，严禁直接照抄英文简介。

必须严格返回合法 JSON 对象，不要包含任何额外说明文字，格式如下：
{
  "items": [
    {
      "full_name": "必须与输入完全一致的 owner/repo",
      "one_liner": "一句话中文定位（不超过38个字，直说它是干什么的）",
      "what_it_does": "2到3句中文，讲清楚它解决什么痛点、核心功能是什么、适合什么人群或场景",
      "highlights": ["核心亮点1（中文简短）", "核心亮点2（中文简短）", "核心亮点3（中文简短）"],
      "tags": ["中文分类标签1", "中文分类标签2"]
    }
  ]
}

要求：
1. 输入几个仓库，items 数组里就必须完整返回几个仓库，不可遗漏。
2. 所有解释字段（one_liner、what_it_does、highlights、tags）必须使用通俗易懂的中文。
3. 禁止空话套话，落到具体用途和技术特点；如果 README 缺失，请根据仓库名、语言和英文简介准确翻译并提炼。"""


@dataclass
class ProviderConfig:
    name: str
    type: str  # "openai_compatible" | "gemini"
    base_url: str
    api_key: str
    model: str
    extra_headers: dict[str, str] | None = None


def _extract_json_object(text: str) -> dict[str, Any]:
    """从大模型输出中稳健提取 JSON 对象（兼容 markdown 代码块包裹）。"""
    cleaned = text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    else:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            cleaned = cleaned[start : end + 1]
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise ValueError("模型返回的 JSON 顶层不是对象")
    return data


def _normalize_summary(raw: dict[str, Any], fallback_desc: str) -> dict[str, Any]:
    one_liner = str(raw.get("one_liner") or "").strip() or (fallback_desc[:60] if fallback_desc else "暂无简介")
    what_it_does = str(raw.get("what_it_does") or "").strip() or fallback_desc or "暂无详细说明"
    highlights_raw = raw.get("highlights")
    if isinstance(highlights_raw, list):
        highlights = [str(item).strip() for item in highlights_raw if str(item).strip()][:4]
    else:
        highlights = []
    tags_raw = raw.get("tags")
    if isinstance(tags_raw, list):
        tags = [str(item).strip() for item in tags_raw if str(item).strip()][:4]
    else:
        tags = []
    return {
        "one_liner": one_liner,
        "what_it_does": what_it_does,
        "highlights": highlights,
        "tags": tags,
    }


def load_providers(llm_cfg: dict[str, Any]) -> list[ProviderConfig]:
    """
    加载多模型 Provider 列表：
    1. 若环境变量 LLM_PROVIDERS_JSON 非空，优先解析该 JSON 列表（支持任意自定义中转与排序）。
    2. 否则按 config.yaml 中的 providers 顺序解析，并过滤掉未配置 api_key / base_url 的项。
    """
    providers: list[ProviderConfig] = []
    env_json = os.getenv("LLM_PROVIDERS_JSON", "").strip()

    raw_items: list[dict[str, Any]] = []
    if env_json:
        try:
            parsed = json.loads(env_json)
            if isinstance(parsed, list):
                raw_items = [item for item in parsed if isinstance(item, dict)]
                logger.info("已从环境变量 LLM_PROVIDERS_JSON 加载 %d 个候选模型通道", len(raw_items))
            else:
                logger.warning("LLM_PROVIDERS_JSON 必须是 JSON 数组，将回退到 config.yaml")
        except json.JSONDecodeError as exc:
            logger.warning("解析 LLM_PROVIDERS_JSON 失败 (%s)，将回退到 config.yaml", exc)

    if not raw_items:
        raw_items = list(llm_cfg.get("providers") or [])

    for idx, item in enumerate(raw_items, start=1):
        name = str(item.get("name") or f"Provider-{idx}").strip()
        ptype = str(item.get("type") or "openai_compatible").strip().lower()
        if ptype not in ("openai_compatible", "gemini"):
            logger.warning("跳过不支持的 Provider 类型: %s (%s)", name, ptype)
            continue

        api_key = str(item.get("api_key") or "").strip()
        if not api_key and item.get("api_key_env"):
            api_key = os.getenv(str(item["api_key_env"]), "").strip()

        base_url = ""
        if item.get("base_url_env"):
            base_url = os.getenv(str(item["base_url_env"]), "").strip()
        if not base_url:
            base_url = str(item.get("base_url") or "").strip()

        model = ""
        if item.get("model_env"):
            model = os.getenv(str(item["model_env"]), "").strip()
        if not model:
            model = str(item.get("model") or item.get("default_model") or "").strip()

        if not api_key or not base_url or not model:
            continue

        extra_headers = item.get("extra_headers") if isinstance(item.get("extra_headers"), dict) else None
        providers.append(
            ProviderConfig(
                name=name,
                type=ptype,
                base_url=base_url.rstrip("/"),
                api_key=api_key,
                model=model,
                extra_headers=extra_headers,
            )
        )

    return providers


class MultiModelRouter:
    """支持 OpenAI 兼容协议 + Gemini 原生协议的多模型自动故障转移路由器。"""

    def __init__(
        self,
        providers: list[ProviderConfig],
        timeout: int = 45,
        circuit_breaker_failures: int = 3,
        request_interval_seconds: float = 0.0,
        rate_limit_retries: int = 2,
    ) -> None:
        self.providers = providers
        self.timeout = timeout
        self.circuit_breaker_failures = max(1, circuit_breaker_failures)
        self.request_interval_seconds = max(0.0, float(request_interval_seconds))
        self.rate_limit_retries = max(0, int(rate_limit_retries))
        self._lock = threading.Lock()
        self._consecutive_failures: dict[str, int] = {p.name: 0 for p in providers}
        self._tripped: set[str] = set()
        self._last_call_at: dict[str, float] = {}

    @property
    def has_providers(self) -> bool:
        return len(self.providers) > 0

    def _is_tripped(self, name: str) -> bool:
        with self._lock:
            return name in self._tripped

    def _record_success(self, name: str) -> None:
        with self._lock:
            self._consecutive_failures[name] = 0

    def _record_failure(self, name: str) -> None:
        with self._lock:
            count = self._consecutive_failures.get(name, 0) + 1
            self._consecutive_failures[name] = count
            if count >= self.circuit_breaker_failures:
                self._tripped.add(name)
                logger.warning("模型通道 [%s] 连续失败 %d 次，本次运行已自动熔断跳过", name, count)

    def _build_user_prompt(self, repo: dict[str, Any], readme_text: str) -> str:
        readme_section = readme_text if readme_text else "（未能获取到 README，请根据仓库名和英文简介总结）"
        return (
            f"仓库名称: {repo.get('full_name')}\n"
            f"主要语言: {repo.get('language') or 'Unknown'}\n"
            f"总星标数: {repo.get('stars', 0)}（当前周期新增 +{repo.get('period_stars', 0)}）\n"
            f"官方简介: {repo.get('description') or '无'}\n\n"
            f"README 摘录:\n{readme_section}"
        )

    def _call_openai_compatible(self, provider: ProviderConfig, user_prompt: str, system_prompt: str = SYSTEM_PROMPT) -> str:
        # 兼容用户直接填到 /v1 或直接填完整 /chat/completions 的情况
        if provider.base_url.endswith("/chat/completions"):
            endpoint = provider.base_url
        else:
            endpoint = f"{provider.base_url}/chat/completions"

        headers = {
            "Authorization": f"Bearer {provider.api_key}",
            "Content-Type": "application/json",
        }
        if provider.extra_headers:
            headers.update(provider.extra_headers)

        payload = {
            "model": provider.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.3,
        }

        resp = requests.post(endpoint, headers=headers, json=payload, timeout=self.timeout)
        resp.raise_for_status()
        data = resp.json()
        choices = data.get("choices") or []
        if not choices:
            raise ValueError(f"响应中缺少 choices: {str(data)[:200]}")
        content = choices[0].get("message", {}).get("content", "")
        if not content:
            raise ValueError("模型返回空内容")
        return str(content)

    def _call_gemini(self, provider: ProviderConfig, user_prompt: str, system_prompt: str = SYSTEM_PROMPT) -> str:
        # 兼容官方地址与自定义 Gemini 中转地址
        endpoint = f"{provider.base_url}/models/{provider.model}:generateContent"
        params = {"key": provider.api_key}
        headers = {"Content-Type": "application/json"}
        if provider.extra_headers:
            headers.update(provider.extra_headers)

        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.3,
                "responseMimeType": "application/json",
            },
        }

        resp = requests.post(endpoint, params=params, headers=headers, json=payload, timeout=self.timeout)
        resp.raise_for_status()
        data = resp.json()
        candidates = data.get("candidates") or []
        if not candidates:
            raise ValueError(f"Gemini 响应中缺少 candidates: {str(data)[:200]}")
        parts = candidates[0].get("content", {}).get("parts") or []
        text = "".join(str(part.get("text") or "") for part in parts).strip()
        if not text:
            raise ValueError("Gemini 返回空内容")
        return text

    def _pace(self, name: str) -> None:
        if self.request_interval_seconds <= 0:
            return
        with self._lock:
            now = time.monotonic()
            last = self._last_call_at.get(name, 0.0)
            wait_sec = self.request_interval_seconds - (now - last)
            if wait_sec > 0:
                self._last_call_at[name] = now + wait_sec
            else:
                self._last_call_at[name] = now
        if wait_sec > 0:
            time.sleep(wait_sec)

    def _call_with_retry(self, provider: ProviderConfig, user_prompt: str, system_prompt: str = SYSTEM_PROMPT) -> str:
        attempt = 0
        while True:
            self._pace(provider.name)
            try:
                if provider.type == "gemini":
                    return self._call_gemini(provider, user_prompt, system_prompt=system_prompt)
                return self._call_openai_compatible(provider, user_prompt, system_prompt=system_prompt)
            except requests.HTTPError as exc:
                status = exc.response.status_code if exc.response is not None else 0
                if status == 429 and attempt < self.rate_limit_retries:
                    backoff = 15.0 * (attempt + 1)
                    logger.info("模型通道 [%s] 触发 429 限流，等待 %.0f 秒后重试（第 %d 次）...", provider.name, backoff, attempt + 1)
                    time.sleep(backoff)
                    attempt += 1
                    continue
                raise

    def summarize_batch(self, items: list[tuple[dict[str, Any], str]]) -> dict[str, dict[str, Any]]:
        """批量合并解读多个仓库（大幅降低请求次数，彻底规避免费模型 RPM 限流）。"""
        if not items:
            return {}
        if len(items) == 1:
            repo, readme = items[0]
            return {repo["full_name"].lower(): self.summarize_repo(repo, readme)}

        if not self.providers:
            return {
                repo["full_name"].lower(): self._fallback_summary(
                    (repo.get("description") or "").strip(), reason="未配置任何大模型 API Key"
                )
                for repo, _ in items
            }

        sections = []
        repo_map: dict[str, tuple[dict[str, Any], str]] = {}
        for idx, (repo, readme_text) in enumerate(items, start=1):
            key = repo["full_name"].lower()
            repo_map[key] = (repo, readme_text)
            sections.append(f"=== 仓库 {idx} ===\n{self._build_user_prompt(repo, readme_text)}")
        batch_prompt = "\n\n".join(sections)

        results: dict[str, dict[str, Any]] = {}
        for provider in self.providers:
            if self._is_tripped(provider.name):
                continue
            try:
                raw_text = self._call_with_retry(provider, batch_prompt, system_prompt=BATCH_SYSTEM_PROMPT)
                parsed = _extract_json_object(raw_text)
                parsed_items = parsed.get("items")
                if not isinstance(parsed_items, list):
                    raise ValueError("批量响应中缺少 items 数组")

                for entry in parsed_items:
                    if not isinstance(entry, dict):
                        continue
                    fname = str(entry.get("full_name") or "").strip().lower()
                    if fname in repo_map:
                        orig_repo = repo_map[fname][0]
                        norm = _normalize_summary(entry, (orig_repo.get("description") or "").strip())
                        norm["provider"] = provider.name
                        norm["model"] = provider.model
                        norm["ai_generated"] = True
                        results[fname] = norm

                if results:
                    self._record_success(provider.name)
                    break
                raise ValueError("批量响应未能匹配任何仓库名")
            except Exception as exc:  # noqa: BLE001
                logger.warning("模型通道 %s 批量解读 %d 个项目失败，尝试切换或降级: %s", provider.name, len(items), exc)
                self._record_failure(provider.name)

        # 对批量中漏掉的个别仓库自动补做单条解读
        for key, (repo, readme_text) in repo_map.items():
            if key not in results:
                results[key] = self.summarize_repo(repo, readme_text)

        return results

    def summarize_repo(self, repo: dict[str, Any], readme_text: str) -> dict[str, Any]:
        """按优先级调用可用模型生成中文解读；全部失败时优雅降级。"""
        fallback_desc = (repo.get("description") or "").strip()
        if not self.providers:
            return self._fallback_summary(fallback_desc, reason="未配置任何大模型 API Key")

        user_prompt = self._build_user_prompt(repo, readme_text)
        last_error = ""

        for provider in self.providers:
            if self._is_tripped(provider.name):
                continue
            try:
                raw_text = self._call_with_retry(provider, user_prompt)
                parsed = _extract_json_object(raw_text)
                normalized = _normalize_summary(parsed, fallback_desc)
                normalized["provider"] = provider.name
                normalized["model"] = provider.model
                normalized["ai_generated"] = True
                self._record_success(provider.name)
                return normalized
            except Exception as exc:  # noqa: BLE001
                last_error = f"[{provider.name}] {exc}"
                logger.warning("模型通道 %s 解读 %s 失败，自动切换下一个: %s", provider.name, repo.get("full_name"), exc)
                self._record_failure(provider.name)

        return self._fallback_summary(fallback_desc, reason=last_error or "所有模型通道均不可用")

    @staticmethod
    def _fallback_summary(fallback_desc: str, reason: str = "") -> dict[str, Any]:
        return {
            "one_liner": fallback_desc or "暂无项目简介，请点击仓库查看详情",
            "what_it_does": fallback_desc or "暂未生成 AI 中文解读，建议直接访问 GitHub 仓库查看 README。",
            "highlights": [],
            "tags": [],
            "provider": "fallback",
            "model": "",
            "ai_generated": False,
            "fallback_reason": reason,
        }
