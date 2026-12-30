"""Polling engine.

Each source runs in its own worker thread on its own clock, so a slow retailer never
delays a fast one. Per-source exponential backoff on 403/429. Drop windows (configured
+ learned from history) switch polling to `active_seconds`. Alerts are de-duplicated
with a cooldown so flickering store counts don't spam.
"""
from __future__ import annotations

import logging
import os
import random
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from . import config as cfgmod
from . import report
from .notify import Notifier
from .sources.base import Blocked
from .sources.bestbuy import BestBuySource
from .sources.demo import DemoSource, seed_history
from .sources.shopify import ShopifySource
from .state import State

log = logging.getLogger("engine")
RETAILER_COLORS = {"bestbuy": 0xFFE000, "shop": 0x9B59B6, "demo": 0x3498DB}
HEAD = {"new": "🆕 NEW LISTING IN STOCK", "instore": "🏬 IN-STORE RESTOCK",
        "online": "🟢 ONLINE RESTOCK", "sellout": "🔴 Sold out"}


def in_drop_window(cfg, now: datetime, extra: list[dict] | None = None) -> str | None:
    for w in list(cfg.drop_windows) + list(extra or []):
        days = [d.lower()[:3] for d in w.get("days", [])]
        if days and now.strftime("%a").lower() not in days:
            continue
        if w["start"] <= now.strftime("%H:%M") <= w["end"]:
            return w.get("name", "drop window")
    return None


def demo_mode() -> bool:
    return os.environ.get("DEMO") == "1"


def build_sources(cfg):
    if demo_mode():
        return [DemoSource(cfg, {})]
    out = []
    s = cfg.sources
    if s.get("bestbuy", {}).get("enabled", True):
        out.append(BestBuySource(cfg, s.get("bestbuy", {})))
    for shop in cfg.shops:
        if shop.get("url"):
            out.append(ShopifySource(cfg, shop))
    return out


def describe(o) -> list[str]:
    lines = []
    if o.store_name:
        lines.append(f"Store: {o.store_name}" + (f" (#{o.store_id})" if o.store_id else ""))
    if o.qty is not None:
        lines.append(f"Qty: {o.qty}")
    if o.price is not None:
        lines.append(f"Price: ${o.price:,.2f}")
    if o.note:
        lines.append(o.note)
    return lines


class Worker(threading.Thread):
    def __init__(self, engine: "Engine", src):
        super().__init__(name=f"w-{src.name}", daemon=True)
        self.engine, self.src = engine, src
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.first = True
        self.next_at = 0.0
        self.last_ms = 0

    def label(self) -> str:
        return getattr(self.src, "label", "") and f"{self.src.name}:{self.src.label}" or self.src.name

    def run(self):
        while not self.stop.is_set():
            now = time.time()
            if self.src.backoff_until > now:
                self.next_at = self.src.backoff_until
                self.wake.wait(self.src.backoff_until - now)
                self.wake.clear()
                continue
            t0 = time.time()
            try:
                obs = self.src.check()
                self.engine.ingest(obs, quiet=self.first)
            except Blocked as e:
                self.src.last_err = str(e)
                log.warning("%s: %s", self.label(), e)
            except Exception as e:  # noqa: BLE001
                self.src.last_err = str(e)[:200]
                log.warning("%s crashed: %s", self.label(), e)
            self.last_ms = int((time.time() - t0) * 1000)
            self.first = False
            delay = self.engine.interval_for(self.src)
            self.next_at = time.time() + delay
            self.wake.wait(delay)
            self.wake.clear()


class Engine:
    def __init__(self, config_path: str, state: State):
        self.config_path = config_path
        self.state = state
        self.cfg = cfgmod.load(config_path)
        self.notify = self._notifier()
        self.workers: list[Worker] = []
        self.window: str | None = None
        self.learned: list[dict] = []
        self._last_alert: dict[str, tuple[float, int | None]] = {}
        self._last_learn = 0.0
        self.started = time.time()
        self.lock = threading.Lock()

    def _notifier(self):
        raw = self.cfg.raw
        return Notifier(self.cfg.discord_webhook, raw.get("ntfy_topic", ""), raw.get("ntfy_server", "https://ntfy.sh"))

    # ---- control ----
    def start(self):
        if demo_mode():
            seed_history(self.state)
        with self.lock:
            self.workers = [Worker(self, s) for s in build_sources(self.cfg)]
            for w in self.workers:
                w.start()
        threading.Thread(target=self._clock, name="clock", daemon=True).start()
        log.info("started %d workers", len(self.workers))

    def reload(self):
        with self.lock:
            for w in self.workers:
                w.stop.set()
                w.wake.set()
            self.cfg = cfgmod.load(self.config_path)
            self.notify = self._notifier()
            self.workers = [Worker(self, s) for s in build_sources(self.cfg)]
            for w in self.workers:
                w.start()
        log.info("config reloaded: %d workers", len(self.workers))

    def scan_now(self):
        for w in self.workers:
            w.wake.set()

    def test_alert(self) -> bool:
        self.state.add_alert("test", "system", "Test alert", "", note="If you see this, alerts work.")
        return self.notify.send_now("✅ PokéStock test", ["Alerts are working."]) if self.notify.enabled else True

    def interval_for(self, src) -> float:
        if src.name == "demo":
            return 5.0
        p = self.cfg.poll
        if src.instore:
            base = float(p["instore_seconds"])
        else:
            base = float(p["active_seconds"] if self.window else p["idle_seconds"])
        return base + random.uniform(0, base * 0.3)

    def status(self) -> dict:
        now = time.time()
        return {
            "demo": demo_mode(), "window": self.window, "learned_windows": self.learned,
            "notify": {"discord": bool(self.notify.discord), "ntfy": bool(self.notify.ntfy)},
            "uptime": int(now - self.started),
            "workers": [{
                "name": w.label(), "instore": w.src.instore, "last_ok": w.src.last_ok, "last_err": w.src.last_err,
                "backoff_until": w.src.backoff_until if w.src.backoff_until > now else 0,
                "next_in": max(0, int(w.next_at - now)), "last_ms": w.last_ms, "requests": w.src.requests,
            } for w in self.workers],
            **self.state.counts(),
        }

    # ---- data path ----
    def ingest(self, obs, quiet: bool):
        for o in obs:
            tr = self.state.observe(o.key, o.retailer, o.store_id, o.title, o.url, o.status, o.qty, o.price, o.store_name)
            if tr.first_seen and quiet:
                continue
            if tr.first_seen and o.status == "in":
                self._alert("new", o)
            elif tr.was == "out" and tr.now == "in":
                self._alert("instore" if o.instore else "online", o)
            elif tr.was == "in" and tr.now == "out" and self.cfg.raw.get("alert_on_sellout"):
                self._alert("sellout", o)

    def _alert(self, kind, o):
        now = time.time()
        cooldown = float(self.cfg.raw.get("alert_cooldown_seconds", 600))
        prev = self._last_alert.get(o.key)
        if prev and kind != "sellout" and now - prev[0] < cooldown:
            if not (o.qty is not None and prev[1] is not None and o.qty > prev[1]):
                return                                    # flicker; suppressed
        self._last_alert[o.key] = (now, o.qty)
        self.state.add_alert(kind, o.retailer, o.title, o.url, o.store_name, o.qty, o.price, o.note)
        self.notify.send(f"{HEAD[kind]} — {o.title}", describe(o) + [o.url], o.url,
                         RETAILER_COLORS.get(o.retailer, 0x2ECC71), ping=kind != "sellout")

    # ---- housekeeping thread ----
    def _clock(self):
        while True:
            try:
                cfg = self.cfg
                now = datetime.now(ZoneInfo(cfg.timezone))
                if cfg.raw.get("auto_windows", True) and time.time() - self._last_learn > 3600:
                    self.learned = report.learn(self.state, cfg.timezone)
                    self._last_learn = time.time()
                was = self.window
                self.window = in_drop_window(cfg, now, self.learned)
                if self.window != was:
                    log.info("drop window: %s", self.window or "none")
                    self.scan_now()
                self.state.flush()
                self._weekly(now)
            except Exception as e:  # noqa: BLE001
                log.warning("clock: %s", e)
            time.sleep(5)

    def _weekly(self, now):
        cfg = self.cfg
        if now.strftime("%a") != cfg.raw.get("report_day", "Sun") or now.hour != int(cfg.raw.get("report_hour", 9)):
            return
        stamp = now.strftime("%Y-%m-%d")
        if self.state.get("last_report") == stamp:
            return
        self.notify.send("📊 Weekly restock pattern report", report.build(self.state, cfg.timezone), ping=False, color=0x3498DB)
        self.state.set("last_report", stamp)
