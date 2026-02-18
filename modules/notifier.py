# modules/notifier.py
from __future__ import annotations

import datetime
import os
from typing import Optional

import requests
import time


def utc_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")


class TelegramNotifier:
    """Minimal Telegram notifier.

    Behavior:
    - dry_run=True: prints instead of sending.
    - dry_run=False: sends via Telegram Bot API using TELEGRAM_BOT_TOKEN env var.

    Notes:
    - `chat_id` must be provided (int-like string or @channelusername for channels).
    - The bot must be able to message the target chat (e.g., user has started the bot,
      or bot is in the group/channel with permission).
    """

    def __init__(self, chat_id: Optional[str], dry_run: bool = True, timeout_s: float = 10.0):
        self.chat_id = chat_id
        self.dry_run = dry_run
        self.timeout_s = float(timeout_s)

    def _get_token(self) -> str:
        tok = os.environ.get("TELEGRAM_BOT_TOKEN")
        if not tok:
            raise RuntimeError(
                "Missing TELEGRAM_BOT_TOKEN env var. Add it to your shell profile and `source` it, or export it before running."
            )
        return tok

    def _request(self, method: str, payload: dict) -> dict:
        token = self._get_token()
        url = f"https://api.telegram.org/bot{token}/{method}"
        try:
            resp = requests.post(url, json=payload, timeout=self.timeout_s)
        except requests.RequestException as e:
            raise RuntimeError(f"Telegram request failed (network): {e}")

        try:
            data = resp.json()
        except Exception:
            data = None

        if resp.status_code != 200:
            desc = None
            if isinstance(data, dict):
                desc = data.get("description")
            raise RuntimeError(f"Telegram request failed HTTP {resp.status_code}: {desc or resp.text}")

        if not isinstance(data, dict) or not data.get("ok"):
            desc = None
            if isinstance(data, dict):
                desc = data.get("description")
            raise RuntimeError(f"Telegram request failed: {desc or data or 'unknown error'}")

        return data

    def get_updates(self, offset: Optional[int] = None, timeout_s: int = 0) -> dict:
        payload: dict = {"timeout": int(timeout_s)}
        if offset is not None:
            payload["offset"] = int(offset)
        return self._request("getUpdates", payload)

    def discover_chat_id(self, max_tries: int = 20, sleep_s: float = 1.0) -> str:
        """Help you find the numeric chat_id for your DM.

        Usage:
        - In Telegram, open your bot and press Start / send any message.
        - Then run a small script that calls this method.

        Returns:
            chat_id as a string.
        """
        last_update_id: Optional[int] = None

        for _ in range(int(max_tries)):
            data = self.get_updates(offset=(last_update_id + 1) if last_update_id is not None else None)
            results = data.get("result") or []
            for upd in results:
                try:
                    last_update_id = int(upd.get("update_id"))
                except Exception:
                    pass

                msg = upd.get("message") or upd.get("edited_message")
                if not isinstance(msg, dict):
                    continue

                chat = msg.get("chat") or {}
                chat_id = chat.get("id")
                if chat_id is None:
                    continue

                # Prefer a private DM chat (type='private') if present.
                chat_type = chat.get("type")
                if chat_type == "private":
                    return str(chat_id)

            time.sleep(float(sleep_s))

        raise RuntimeError(
            "Could not discover chat_id from getUpdates. Make sure you opened the bot chat and sent a message, then try again."
        )

    def send_message(self, text: str) -> bool:
        if self.dry_run:
            print(f"📨 [DRY_RUN telegram] chat_id={self.chat_id} text={text}")
            return True

        # For DMs, Telegram requires a numeric chat_id. @username only works for channels/supergroups.
        if not self.chat_id:
            raise RuntimeError(
                "telegram_chat_id is not set. For DMs you must use the numeric chat_id. "
                "Use TelegramNotifier.discover_chat_id() after sending your bot a message, then set user.telegram_chat_id in config.yaml."
            )

        payload = {
            "chat_id": self.chat_id,
            "text": text,
            "disable_web_page_preview": True,
        }

        # sendMessage
        self._request("sendMessage", payload)
        return True