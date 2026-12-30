"""Demo source: a made-up catalog whose stock flips at random.

Lets anyone try the dashboard, alerts and history without an API key and without
sending a request to any store.
"""
from __future__ import annotations

import random
import time

from .base import Observation, Source

CATALOG = [("etb", "Sample Pokemon Elite Trainer Box", 49.99), ("bundle", "Sample Pokemon Booster Bundle", 26.94),
           ("tin", "Sample Pokemon Collector Tin", 24.99), ("box", "Sample Pokemon Booster Box", 160.00)]
STORES = [("", ""), ("101", "Demo Store North"), ("102", "Demo Store South")]


class DemoSource(Source):
    name = "demo"

    def __init__(self, cfg, opts):
        super().__init__(cfg, opts)
        self.rng = random.Random(opts.get("seed"))
        self.stock = {(p[0], s[0]): self.rng.random() < 0.3 for p in CATALOG for s in STORES}

    def check(self) -> list[Observation]:
        self.last_ok = time.time()
        flip = self.rng.choice(list(self.stock))
        self.stock[flip] = not self.stock[flip]
        out = []
        for sku, title, price in CATALOG:
            for sid, sname in STORES:
                up = self.stock[(sku, sid)]
                out.append(Observation("demo", f"demo:{sku}:{sid or 'online'}", title, f"https://example.com/{sku}",
                                       self.status_from_flag(up), store_id=sid, store_name=sname,
                                       price=price, note="demo data", instore=bool(sid)))
        return out


def seed_history(state, weeks: int = 5) -> None:
    """Add sample restocks to an empty demo database so the Patterns tab has something to show."""
    if state.restock_events(0):
        return
    week, now = 7 * 86400, time.time()
    for w in range(1, weeks + 1):
        state.add_history(now - w * week, "demo:seed", "demo", "101", "Sample Pokemon Elite Trainer Box", "in")
