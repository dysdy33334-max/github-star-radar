from __future__ import annotations

import html
import logging
import os
import smtplib
from email.header import Header
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr
from typing import Any

import requests

logger = logging.getLogger(__name__)


def _fmt_num(val: int) -> str:
    return f"{val:,}"


def build_wechat_markdown(
    report: dict[str, Any],
    site_url: str = "",
    daily_top_n: int = 8,
    period_highlight_n: int = 3,
) -> tuple[str, str]:
    """构建适合个人微信阅读（PushPlus / Server酱）的 Markdown 日报。"""
    date_str = report.get("date", "")
    periods = report.get("periods") or {}
    daily = periods.get("daily") or []
    weekly = periods.get("weekly") or []
    monthly = periods.get("monthly") or []

    title = f"GitHub 星标飙升雷达｜{date_str}"
    lines: list[str] = [
        f"## 📡 GitHub 星标飙升雷达（{date_str}）",
        "",
        f"> 今日抓取：日榜 **{len(daily)}** 项 · 周榜 **{len(weekly)}** 项 · 月榜 **{len(monthly)}** 项",
        "",
        "### 🔥 今日飙升 Top 精选",
        "",
    ]

    if not daily:
        lines.append("今日暂未抓取到有效项目，请稍后查看完整看板。")
        lines.append("")
    else:
        for idx, repo in enumerate(daily[:daily_top_n], start=1):
            summary = repo.get("summary") or {}
            one_liner = summary.get("one_liner") or repo.get("description") or "暂无简介"
            highlights = summary.get("highlights") or []
            lang = repo.get("language") or "Unknown"
            badge = " 🆕黑马" if repo.get("is_new_rising") else ""

            lines.append(
                f"**{idx}. [{repo['full_name']}]({repo['url']})**{badge}  \n"
                f"⭐ {_fmt_num(repo.get('stars', 0))}（**今日 +{_fmt_num(repo.get('period_stars', 0))}**）｜`{lang}`"
            )
            lines.append(f"- **用途**：{one_liner}")
            if highlights:
                lines.append(f"- **亮点**：{'；'.join(highlights[:3])}")
            lines.append("")

    if weekly:
        lines.append("---")
        lines.append("### 📈 近 7 天飙升榜首速览")
        lines.append("")
        for repo in weekly[:period_highlight_n]:
            summary = repo.get("summary") or {}
            one_liner = summary.get("one_liner") or repo.get("description") or "暂无简介"
            lines.append(
                f"- **[{repo['full_name']}]({repo['url']})**（7天 +{_fmt_num(repo.get('period_stars', 0))}）：{one_liner}"
            )
        lines.append("")

    if monthly:
        lines.append("### 🚀 近 30 天飙升榜首速览")
        lines.append("")
        for repo in monthly[:period_highlight_n]:
            summary = repo.get("summary") or {}
            one_liner = summary.get("one_liner") or repo.get("description") or "暂无简介"
            lines.append(
                f"- **[{repo['full_name']}]({repo['url']})**（30天 +{_fmt_num(repo.get('period_stars', 0))}）：{one_liner}"
            )
        lines.append("")

    if site_url:
        lines.append("---")
        lines.append(f"🌐 **[点此打开完整 Web 看板（1天 / 7天 / 30天全量榜单与历史归档）]({site_url})**")

    return title, "\n".join(lines)


def build_email_html(
    report: dict[str, Any],
    site_url: str = "",
    daily_top_n: int = 8,
    period_highlight_n: int = 3,
) -> str:
    """构建适配微信「QQ邮箱提醒」与手机/电脑阅读的精美 HTML 日报邮件。"""
    esc = html.escape
    date_str = esc(str(report.get("date", "")))
    periods = report.get("periods") or {}
    daily = periods.get("daily") or []
    weekly = periods.get("weekly") or []
    monthly = periods.get("monthly") or []

    daily_cards: list[str] = []
    for idx, repo in enumerate(daily[:daily_top_n], start=1):
        s = repo.get("summary") or {}
        one_liner = esc(str(s.get("one_liner") or repo.get("description") or "暂无简介"))
        what_it_does = esc(str(s.get("what_it_does") or ""))
        if what_it_does == one_liner:
            what_it_does = ""
        highlights = [esc(str(h)) for h in (s.get("highlights") or [])[:3] if str(h).strip()]
        lang = esc(str(repo.get("language") or "Unknown"))
        badge = (
            '<span style="background:#fff7ed;color:#c2410c;font-size:11px;padding:2px 6px;'
            'border-radius:999px;margin-left:6px;font-weight:600;">🆕 黑马</span>'
            if repo.get("is_new_rising")
            else ""
        )
        hl_html = ""
        if highlights:
            items = "".join(f'<li style="margin:3px 0;color:#475569;">{h}</li>' for h in highlights)
            hl_html = f'<ul style="margin:8px 0 0;padding-left:18px;font-size:13px;">{items}</ul>'
        what_html = (
            f'<p style="margin:6px 0 0;font-size:13px;color:#475569;line-height:1.55;">{what_it_does}</p>'
            if what_it_does
            else ""
        )

        daily_cards.append(
            f"""
            <div style="background:#ffffff;border:1px solid #e2e8f0;border-radius:12px;padding:14px 16px;margin-bottom:12px;">
              <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px;">
                <div style="font-size:15px;font-weight:700;">
                  <span style="color:#2563eb;margin-right:4px;">#{idx}</span>
                  <a href="{esc(repo['url'])}" style="color:#0f172a;text-decoration:none;">{esc(repo['full_name'])}</a>
                  {badge}
                </div>
                <span style="background:#ecfdf5;color:#047857;font-size:12px;font-weight:700;padding:2px 8px;border-radius:999px;">
                  今日 +{_fmt_num(repo.get('period_stars', 0))}
                </span>
              </div>
              <div style="margin-top:6px;font-size:12px;color:#64748b;">
                ⭐ {_fmt_num(repo.get('stars', 0))} &nbsp;·&nbsp; 🍴 {_fmt_num(repo.get('forks', 0))} &nbsp;·&nbsp; 💻 {lang}
              </div>
              <p style="margin:8px 0 0;font-size:14px;font-weight:600;color:#0f172a;line-height:1.5;">{one_liner}</p>
              {what_html}
              {hl_html}
            </div>
            """
        )

    def _period_rows(items: list[dict[str, Any]], label: str) -> str:
        if not items:
            return ""
        rows = []
        for repo in items[:period_highlight_n]:
            s = repo.get("summary") or {}
            one_liner = esc(str(s.get("one_liner") or repo.get("description") or "暂无简介"))
            rows.append(
                f'<li style="margin:6px 0;font-size:13.5px;color:#334155;line-height:1.5;">'
                f'<a href="{esc(repo["url"])}" style="color:#2563eb;font-weight:600;text-decoration:none;">{esc(repo["full_name"])}</a>'
                f' <span style="color:#047857;font-weight:600;">({label} +{_fmt_num(repo.get("period_stars", 0))})</span>：'
                f'{one_liner}</li>'
            )
        return f'<ul style="margin:8px 0 16px;padding-left:18px;">{"".join(rows)}</ul>'

    site_btn = (
        f"""
        <div style="text-align:center;margin:22px 0 8px;">
          <a href="{esc(site_url)}" style="display:inline-block;background:#2563eb;color:#ffffff;font-size:14px;font-weight:600;
             padding:11px 22px;border-radius:10px;text-decoration:none;">
            🌐 打开完整 Web 看板（1天 / 7天 / 30天与历史归档）
          </a>
        </div>
        """
        if site_url
        else ""
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head><meta charset="UTF-8" /></head>
<body style="margin:0;padding:16px;background:#f8fafc;font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif;">
  <div style="max-width:680px;margin:0 auto;">
    <div style="background:linear-gradient(135deg,#0f172a,#1e3a8a);color:#ffffff;border-radius:14px;padding:18px 20px;margin-bottom:16px;">
      <div style="font-size:19px;font-weight:700;">📡 GitHub 星标飙升雷达｜{date_str}</div>
      <div style="margin-top:6px;font-size:13px;color:#cbd5e1;">
        今日抓取：日榜 {len(daily)} 项 · 周榜 {len(weekly)} 项 · 月榜 {len(monthly)} 项
      </div>
    </div>

    <h3 style="margin:0 0 10px;font-size:15px;color:#0f172a;">🔥 今日飙升 Top 精选</h3>
    {''.join(daily_cards) or '<p style="color:#64748b;">今日暂未抓取到有效项目。</p>'}

    <div style="background:#ffffff;border:1px solid #e2e8f0;border-radius:12px;padding:14px 16px;margin-top:14px;">
      <h3 style="margin:0;font-size:14.5px;color:#0f172a;">📈 近 7 天飙升榜首速览</h3>
      {_period_rows(weekly, "7天")}
      <h3 style="margin:12px 0 0;font-size:14.5px;color:#0f172a;">🚀 近 30 天飙升榜首速览</h3>
      {_period_rows(monthly, "30天")}
    </div>

    {site_btn}
    <p style="text-align:center;font-size:12px;color:#94a3b8;margin-top:18px;">
      由 GitHub Star Radar 自动生成 · 建议配合微信「QQ邮箱提醒」随时查看
    </p>
  </div>
</body>
</html>"""


def _infer_smtp_host(smtp_user: str) -> str:
    lower = smtp_user.lower()
    if lower.endswith("@qq.com") or lower.endswith("@foxmail.com"):
        return "smtp.qq.com"
    if lower.endswith("@163.com"):
        return "smtp.163.com"
    if lower.endswith("@126.com"):
        return "smtp.126.com"
    if lower.endswith("@gmail.com"):
        return "smtp.gmail.com"
    if lower.endswith("@outlook.com") or lower.endswith("@hotmail.com"):
        return "smtp.office365.com"
    return ""


class WeChatNotifier:
    """支持 SMTP 邮件（配合微信 QQ 邮箱提醒）、PushPlus 与 Server酱多通道推送。"""

    def __init__(self, timeout: int = 20) -> None:
        self.timeout = timeout
        self.pushplus_token = os.getenv("PUSHPLUS_TOKEN", "").strip()
        self.serverchan_sendkey = os.getenv("SERVERCHAN_SENDKEY", "").strip()
        self.smtp_user = os.getenv("SMTP_USER", "").strip()
        self.smtp_password = os.getenv("SMTP_PASSWORD", "").strip()
        self.smtp_host = os.getenv("SMTP_HOST", "").strip() or _infer_smtp_host(self.smtp_user)
        self.smtp_port = int(os.getenv("SMTP_PORT", "465").strip() or "465")
        raw_to = os.getenv("EMAIL_TO", "").strip() or self.smtp_user
        self.email_to = [addr.strip() for addr in raw_to.split(",") if addr.strip()]

    @property
    def is_configured(self) -> bool:
        return bool(self.pushplus_token or self.serverchan_sendkey or (self.smtp_user and self.smtp_password and self.smtp_host))

    def send(self, title: str, markdown_content: str, html_content: str = "") -> dict[str, bool]:
        results: dict[str, bool] = {}

        if self.smtp_user and self.smtp_password and self.smtp_host and self.email_to:
            results["email"] = self._send_email(title, html_content or markdown_content, markdown_content)

        if self.pushplus_token:
            results["pushplus"] = self._send_pushplus(title, markdown_content)

        if self.serverchan_sendkey:
            results["serverchan"] = self._send_serverchan(title, markdown_content)

        if not results:
            logger.info("未配置任何推送通道（SMTP_USER / PUSHPLUS_TOKEN / SERVERCHAN_SENDKEY），跳过推送")

        return results

    def _send_email(self, title: str, html_content: str, plain_fallback: str) -> bool:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = Header(title, "utf-8")
        msg["From"] = formataddr((str(Header("GitHub星标雷达", "utf-8")), self.smtp_user))
        msg["To"] = ", ".join(self.email_to)

        msg.attach(MIMEText(plain_fallback, "plain", "utf-8"))
        msg.attach(MIMEText(html_content, "html", "utf-8"))

        try:
            if self.smtp_port == 465:
                with smtplib.SMTP_SSL(self.smtp_host, self.smtp_port, timeout=self.timeout) as server:
                    server.login(self.smtp_user, self.smtp_password)
                    server.sendmail(self.smtp_user, self.email_to, msg.as_string())
            else:
                with smtplib.SMTP(self.smtp_host, self.smtp_port, timeout=self.timeout) as server:
                    server.starttls()
                    server.login(self.smtp_user, self.smtp_password)
                    server.sendmail(self.smtp_user, self.email_to, msg.as_string())
            logger.info("SMTP 邮件推送成功 -> %s", ", ".join(self.email_to))
            return True
        except Exception as exc:  # noqa: BLE001
            logger.error("SMTP 邮件推送失败: %s", exc)
            return False

    def _send_pushplus(self, title: str, content: str) -> bool:
        url = "https://www.pushplus.plus/send"
        payload = {
            "token": self.pushplus_token,
            "title": title,
            "content": content,
            "template": "markdown",
        }
        try:
            resp = requests.post(url, json=payload, timeout=self.timeout)
            resp.raise_for_status()
            data = resp.json()
            if data.get("code") == 200:
                logger.info("PushPlus 个人微信推送成功")
                return True
            logger.warning("PushPlus 推送返回异常: %s", data)
            return False
        except (requests.RequestException, ValueError) as exc:
            logger.error("PushPlus 推送失败: %s", exc)
            return False

    def _send_serverchan(self, title: str, content: str) -> bool:
        url = f"https://sctapi.ftqq.com/{self.serverchan_sendkey}.send"
        payload = {
            "title": title[:32],
            "desp": content,
        }
        try:
            resp = requests.post(url, data=payload, timeout=self.timeout)
            resp.raise_for_status()
            data = resp.json()
            if data.get("code") == 0:
                logger.info("Server酱 个人微信推送成功")
                return True
            logger.warning("Server酱 推送返回异常: %s", data)
            return False
        except (requests.RequestException, ValueError) as exc:
            logger.error("Server酱 推送失败: %s", exc)
            return False
