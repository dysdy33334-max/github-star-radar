from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.llm_router import MultiModelRouter, ProviderConfig, load_providers
from src.notifier import WeChatNotifier, build_email_html, build_wechat_markdown


class TestMultiModelRouter(unittest.TestCase):
    def test_load_providers_from_json_env(self) -> None:
        custom_json = json.dumps(
            [
                {
                    "name": "RelayA",
                    "type": "openai_compatible",
                    "base_url": "https://relay-a.example.com/v1",
                    "api_key": "sk-a",
                    "model": "gpt-4o-mini",
                },
                {
                    "name": "GeminiB",
                    "type": "gemini",
                    "base_url": "https://generativelanguage.googleapis.com/v1beta",
                    "api_key": "AIza-b",
                    "model": "gemini-2.5-flash",
                },
            ]
        )
        with patch.dict(os.environ, {"LLM_PROVIDERS_JSON": custom_json}, clear=False):
            providers = load_providers({"providers": []})
        self.assertEqual(len(providers), 2)
        self.assertEqual(providers[0].name, "RelayA")
        self.assertEqual(providers[1].type, "gemini")

    def test_fallback_from_failed_openai_to_gemini(self) -> None:
        providers = [
            ProviderConfig("RelayDown", "openai_compatible", "https://down.local/v1", "sk-1", "m1"),
            ProviderConfig("GeminiBackup", "gemini", "https://gemini.local/v1beta", "key-2", "gemini-2.5-flash"),
        ]
        router = MultiModelRouter(providers, timeout=5, circuit_breaker_failures=2)

        gemini_resp = MagicMock()
        gemini_resp.raise_for_status.return_value = None
        gemini_resp.json.return_value = {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {
                                "text": json.dumps(
                                    {
                                        "one_liner": "自动监控 GitHub 热门项目的雷达工具",
                                        "what_it_does": "每天定时抓取星标飙升项目并用 AI 总结用途。",
                                        "highlights": ["支持自定义中转", "个人微信推送"],
                                        "tags": ["效率工具", "开源监控"],
                                    },
                                    ensure_ascii=False,
                                )
                            }
                        ]
                    }
                }
            ]
        }

        def fake_post(url: str, **kwargs):
            if "down.local" in url:
                raise RuntimeError("503 Service Unavailable")
            return gemini_resp

        with patch("src.llm_router.requests.post", side_effect=fake_post) as mock_post:
            repo = {"full_name": "demo/repo", "language": "Python", "stars": 500, "period_stars": 120, "description": "demo"}
            res1 = router.summarize_repo(repo, "# Demo README")
            self.assertTrue(res1["ai_generated"])
            self.assertEqual(res1["provider"], "GeminiBackup")
            self.assertIn("雷达工具", res1["one_liner"])

            # 再调用一次，RelayDown 达到 2 次连续失败后触发熔断
            router.summarize_repo(repo, "# Demo README")
            # 第 3 次应直接跳过 RelayDown，只调用 GeminiBackup 1 次
            before_count = mock_post.call_count
            res3 = router.summarize_repo(repo, "# Demo README")
            self.assertTrue(res3["ai_generated"])
            self.assertEqual(mock_post.call_count - before_count, 1)

    def test_graceful_fallback_when_all_providers_fail(self) -> None:
        providers = [
            ProviderConfig("BadRelay", "openai_compatible", "https://bad.local/v1", "sk-1", "m1"),
        ]
        router = MultiModelRouter(providers, timeout=5)
        with patch("src.llm_router.requests.post", side_effect=RuntimeError("timeout")):
            repo = {"full_name": "demo/fail", "description": "Original English description"}
            res = router.summarize_repo(repo, "")
        self.assertFalse(res["ai_generated"])
        self.assertEqual(res["provider"], "fallback")
        self.assertEqual(res["one_liner"], "Original English description")


class TestNotifierFormatting(unittest.TestCase):
    def test_build_wechat_markdown(self) -> None:
        report = {
            "date": "2026-11-24",
            "periods": {
                "daily": [
                    {
                        "full_name": "foo/bar",
                        "url": "https://github.com/foo/bar",
                        "stars": 1200,
                        "period_stars": 350,
                        "language": "Python",
                        "is_new_rising": True,
                        "summary": {
                            "one_liner": "超快 AI 知识库工具",
                            "highlights": ["零配置", "本地运行"],
                        },
                    }
                ],
                "weekly": [
                    {
                        "full_name": "week/top",
                        "url": "https://github.com/week/top",
                        "stars": 5000,
                        "period_stars": 2100,
                        "summary": {"one_liner": "本周霸榜项目"},
                    }
                ],
                "monthly": [
                    {
                        "full_name": "month/top",
                        "url": "https://github.com/month/top",
                        "stars": 15000,
                        "period_stars": 9800,
                        "summary": {"one_liner": "本月霸榜项目"},
                    }
                ],
            },
        }
        title, md = build_wechat_markdown(report, site_url="https://demo.github.io/radar/")
        self.assertIn("2026-11-24", title)
        self.assertIn("foo/bar", md)
        self.assertIn("近 7 天飙升榜首速览", md)
        self.assertIn("近 30 天飙升榜首速览", md)
        self.assertIn("https://demo.github.io/radar/", md)

        html_doc = build_email_html(report, site_url="https://demo.github.io/radar/")
        self.assertIn("<!DOCTYPE html>", html_doc)
        self.assertIn("foo/bar", html_doc)
        self.assertIn("超快 AI 知识库工具", html_doc)

    def test_send_email_smtp_ssl(self) -> None:
        env = {
            "SMTP_USER": "demo@qq.com",
            "SMTP_PASSWORD": "fake-auth-code",
            "PUSHPLUS_TOKEN": "",
            "SERVERCHAN_SENDKEY": "",
        }
        mock_smtp = MagicMock()
        with patch.dict(os.environ, env, clear=False), patch("src.notifier.smtplib.SMTP_SSL") as smtp_cls:
            smtp_cls.return_value.__enter__.return_value = mock_smtp
            notifier = WeChatNotifier()
            self.assertEqual(notifier.smtp_host, "smtp.qq.com")
            res = notifier.send("测试标题", "markdown body", html_content="<h1>Hi</h1>")
        self.assertEqual(res, {"email": True})
        mock_smtp.login.assert_called_once_with("demo@qq.com", "fake-auth-code")
        mock_smtp.sendmail.assert_called_once()


if __name__ == "__main__":
    unittest.main()
