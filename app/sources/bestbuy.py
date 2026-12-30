"""Best Buy via its official developer API (free key at developer.bestbuy.com).

Two requests per cycle regardless of how many SKUs: `sku in(...)` batching.
Daily budget on the free key is 50,000 calls; at 60s idle that's ~2,900/day.
"""
from __future__ import annotations

import time
from dataclasses import replace

from ..config import matches
from .base import Blocked, Observation, Source

API = "https://api.bestbuy.com/v1"
SHOW = "sku,name,onlineAvailability,salePrice,url"


class BestBuySource(Source):
    name = "bestbuy"

    def __init__(self, cfg, opts):
        super().__init__(cfg, opts)
        self.key = opts.get("api_key", "")
        self._in_stores: dict[str, Observation] = {}
        self.skus: set[str] = set(str(s) for s in opts.get("skus", []))
        self._last_discover = 0.0
        self._last_instore = 0.0
        self._names: dict[str, tuple[str, str]] = {}

    def _discover(self):
        if time.time() - self._last_discover < 600:
            return
        self._last_discover = time.time()
        try:
            data = self.get_json(f"{API}/products(search=pokemon&search=cards)",
                                 params={"apiKey": self.key, "format": "json", "pageSize": 100, "show": SHOW})
            for p in data.get("products", []):
                if matches(self.cfg, p.get("name", "")):
                    self.skus.add(str(p["sku"]))
        except Blocked:
            raise
        except Exception as e:  # noqa: BLE001
            self.log.debug("discover failed: %s", e)

    @staticmethod
    def parse_products(data: dict) -> list[Observation]:
        out = []
        for p in data.get("products", []):
            sku = str(p["sku"])
            url = p.get("url") or f"https://www.bestbuy.com/site/{sku}.p"
            out.append(Observation("bestbuy", f"bestbuy:{sku}:online", p.get("name", sku), url,
                                   "in" if p.get("onlineAvailability") else "out", price=p.get("salePrice")))
        return out

    @staticmethod
    def parse_stores(data: dict, names: dict[str, tuple[str, str]]) -> list[Observation]:
        out = []
        for st in data.get("stores", []):
            sid = str(st.get("storeId"))
            for p in st.get("products", []) or []:
                sku = str(p.get("sku"))
                name, url = names.get(sku, (f"Best Buy {sku}", f"https://www.bestbuy.com/site/{sku}.p"))
                out.append(Observation("bestbuy", f"bestbuy:{sku}:store:{sid}", name, url, "in",
                                       store_id=sid, store_name=st.get("name", sid), instore=True))
        return out

    def sold_out(self, found: list[Observation]) -> list[Observation]:
        """Best Buy only lists stores that have the item, so a store that drops off the
        list has sold out. Without this, it would show as in stock forever."""
        now = {o.key: o for o in found}
        gone = [replace(o, status="out") for k, o in self._in_stores.items() if k not in now]
        self._in_stores = now
        return gone

    def check(self) -> list[Observation]:
        if not self.key:
            return []
        self._discover()
        obs: list[Observation] = []
        hot = [s for s in sorted(self.skus) if self.due(s)]
        if hot:
            data = self.get_json(f"{API}/products(sku in({','.join(hot)}))",
                                 params={"apiKey": self.key, "format": "json", "pageSize": 100, "show": SHOW})
            got = self.parse_products(data)
            for o in got:
                sku = o.key.split(":")[1]
                self._names[sku] = (o.title, o.url)
                self.mark(sku, o.status)
            obs.extend(got)
        if self.cfg.zip and self.skus and time.time() - self._last_instore >= float(self.cfg.poll.get("instore_seconds", 300)):
            self._last_instore = time.time()
            data = self.get_json(
                f"{API}/stores(area({self.cfg.zip},{self.cfg.radius_miles}))+products(sku in({','.join(sorted(self.skus))}))",
                params={"apiKey": self.key, "format": "json", "pageSize": 100, "show": "storeId,name,products.sku"},
            )
            found = self.parse_stores(data, self._names)
            obs.extend(found + self.sold_out(found))
        return obs
