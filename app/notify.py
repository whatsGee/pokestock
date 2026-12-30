"""Notifiers. All sends go through a background queue so the scan loop never waits
on Discord or ntfy. Supports Discord webhooks and ntfy.sh (free push, no account)."""
from __future__ import annotations

import logging
import queue
import threading
import time

import httpx

log = logging.getLogger("notify")


class Notifier:
    def __init__(self, discord_webhook: str = "", ntfy_topic: str = "", ntfy_server: str = "https://ntfy.sh"):
        self.discord = discord_webhook.strip() if discord_webhook and "discord.com/api/webhooks" in discord_webhook else ""
        self.ntfy = f"{ntfy_server.rstrip('/')}/{ntfy_topic.strip()}" if ntfy_topic and ntfy_topic.strip() else ""
        self.client = httpx.Client(timeout=10)
        self.q: queue.Queue = queue.Queue()
        threading.Thread(target=self._worker, name="notify", daemon=True).start()

    @property
    def enabled(self) -> bool:
        return bool(self.discord or self.ntfy)

    def send(self, title: str, lines: list[str], url: str | None = None, color: int = 0x2ECC71, ping: bool = True) -> bool:
        if not self.enabled:
            return True
        self.q.put((title, lines, url, color, ping))
        return True

    def send_now(self, title, lines, url=None, color=0x2ECC71, ping=False) -> bool:
        """Synchronous send, used by the test button so the UI can report success."""
        ok = True
        if self.discord:
            ok &= self._discord(title, lines, url, color, ping)
        if self.ntfy:
            ok &= self._ntfy(title, lines, url, ping)
        return ok

    def _worker(self):
        while True:
            item = self.q.get()
            try:
                self.send_now(*item)
            except Exception as e:  # noqa: BLE001
                log.warning("notify failed: %s", e)

    def _discord(self, title, lines, url, color, ping) -> bool:
        embed = {"title": title[:250], "description": "\n".join(lines)[:3900], "color": color}
        if url:
            embed["url"] = url
        payload = {"content": "@everyone" if ping else "", "embeds": [embed]}
        for _ in range(3):
            try:
                r = self.client.post(self.discord, json=payload)
                if r.status_code == 429:
                    time.sleep(min(float(r.headers.get("Retry-After", "1")), 5))
                    continue
                r.raise_for_status()
                return True
            except Exception as e:  # noqa: BLE001
                log.warning("discord send failed: %s", e)
                time.sleep(1)
        return False

    def _ntfy(self, title, lines, url, ping) -> bool:
        headers = {
            "Title": title.encode("ascii", "ignore").decode().strip() or "PokéStock",
            "Priority": "high" if ping else "default",
            "Tags": "bell" if ping else "information_source",
        }
        if url:
            headers["Click"] = url
        try:
            r = self.client.post(self.ntfy, content="\n".join(lines).encode("utf-8"), headers=headers)
            r.raise_for_status()
            return True
        except Exception as e:  # noqa: BLE001
            log.warning("ntfy send failed: %s", e)
            return False
