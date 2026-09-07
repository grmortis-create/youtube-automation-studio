"""Outbound notifications (Discord / Telegram / Slack / generic webhook).

Fires on key events (video ready, published, job failed, channel decisions) so
you're kept in the loop without watching the dashboard. Configure in Settings:
  notify_webhook   — a Discord/Slack/custom webhook URL (or any URL for 'generic')
  notify_type      — discord | slack | telegram | generic   (default discord)
  notify_on        — list of events to send  (default ready, published, failed)
  telegram_token / telegram_chat_id — for Telegram
Everything is best-effort and never raises.
"""
from __future__ import annotations

import logging

import httpx

from ..config import settings

log = logging.getLogger("notify")

DEFAULT_EVENTS = ["ready", "published", "failed", "viral"]


def enabled() -> bool:
    typ = settings.get("notify_type", "discord")
    if typ == "telegram":
        return bool(settings.get("telegram_token") and settings.get("telegram_chat_id"))
    return bool(settings.get("notify_webhook"))


def notify(event: str, title: str, message: str = "", *, data: dict | None = None) -> None:
    try:
        events = settings.get("notify_on") or DEFAULT_EVENTS
        if event not in events:
            return
        typ = settings.get("notify_type", "discord")
        text = f"{title}\n{message}".strip()
        with httpx.Client(timeout=10) as c:
            if typ == "telegram":
                token = settings.get("telegram_token")
                chat = settings.get("telegram_chat_id")
                if not token or not chat:
                    return
                c.post(f"https://api.telegram.org/bot{token}/sendMessage",
                       json={"chat_id": chat, "text": f"🎬 {text}", "disable_web_page_preview": False})
                return
            url = settings.get("notify_webhook")
            if not url:
                return
            if typ == "discord":
                c.post(url, json={"content": f"**🎬 {title}**\n{message}"})
            elif typ == "slack":
                c.post(url, json={"text": f"🎬 *{title}*\n{message}"})
            else:  # generic
                c.post(url, json={"event": event, "title": title, "message": message, "data": data or {}})
    except Exception as e:  # noqa: BLE001
        log.debug("notify failed: %s", e)
