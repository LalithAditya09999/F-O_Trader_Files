"""
Push alerts off-screen, so the trader gets them on his phone.

Telegram: create a bot with @BotFather, send it one message, then set
  TELEGRAM_BOT_TOKEN = <token from BotFather>
  TELEGRAM_CHAT_ID   = <your chat id>   (from https://api.telegram.org/bot<TOKEN>/getUpdates)
as environment variables before starting the server. Without them this is a no-op.
"""

import logging
import os
import queue
import threading

import requests

log = logging.getLogger("notifier")
_q: queue.Queue = queue.Queue(maxsize=500)
_started = False


def configured():
    return bool(os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID"))


def _worker():
    while True:
        text = _q.get()
        try:
            r = requests.post(
                f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN']}/sendMessage",
                json={"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": text, "disable_web_page_preview": True},
                timeout=10,
            )
            if r.status_code != 200:
                log.warning("Telegram send failed: %s %s", r.status_code, r.text[:200])
        except Exception as e:
            log.warning("Telegram send failed: %s", e)


def push(level, message):
    """Queue a message; never blocks the trading loop."""
    global _started
    if not configured():
        return
    if not _started:
        threading.Thread(target=_worker, name="notifier", daemon=True).start()
        _started = True
    icon = {"crit": "🚨", "warn": "🔔"}.get(level, "ℹ️")
    try:
        _q.put_nowait(f"{icon} {message}")
    except queue.Full:
        log.warning("notification queue full, dropping message")
