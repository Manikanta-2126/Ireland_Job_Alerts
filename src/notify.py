"""Telegram notifications."""
import html
import os
from datetime import datetime, timezone

import requests

from filters import looks_like_shift_role


def _creds():
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        raise RuntimeError("TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID must be set as secrets")
    return token, chat_id


def send(text: str) -> None:
    token, chat_id = _creds()
    r = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json={
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        },
        timeout=20,
    )
    if r.status_code != 200:
        # Never print the URL: it contains the bot token.
        raise RuntimeError(f"Telegram send failed: HTTP {r.status_code} {r.text[:200]}")


def _ago(iso: str) -> str:
    if not iso:
        return "time unknown"
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        mins = int((datetime.now(timezone.utc) - dt).total_seconds() // 60)
    except ValueError:
        return "time unknown"
    if mins < 0:
        mins = 0
    if mins < 60:
        return f"{mins} min ago"
    if mins < 24 * 60:
        return f"{mins // 60} h ago"
    return f"{mins // (24 * 60)} d ago"


def format_job(job: dict) -> str:
    esc = html.escape
    lines = [
        f"<b>{esc(job['title'])}</b>",
        f"{esc(job['company'])} | {esc(job['location'])}",
        f"Posted: {esc(_ago(job.get('posted', '')))}",
    ]
    if looks_like_shift_role(job["title"]):
        lines.append("Shift-based role")
    lines.append(f"<a href=\"{esc(job['url'], quote=True)}\">Apply</a>")
    return "\n".join(lines)


def format_digest(jobs: list) -> str:
    esc = html.escape
    out = [f"<b>Daily digest: {len(jobs)} support/systems roles</b>"]
    for j in jobs:
        out.append(f"- <a href=\"{esc(j['url'], quote=True)}\">{esc(j['title'])}</a>, "
                   f"{esc(j['company'])}, {esc(j['location'])}")
    return "\n".join(out)
