"""Local card shops. Most run Shopify, and every Shopify store publishes
/products.json publicly (paged, 250/page). Give it the shop's base URL and it will
find every Pokémon product and watch stock flips. Also catches NEW products the shop
lists, e.g. a preorder going up.
"""
from __future__ import annotations

from ..config import matches
from .base import Blocked, Observation, Source


class ShopifySource(Source):
    name = "shopify"
    instore = True   # slow cadence; shops don't flip by the second

    def __init__(self, cfg, opts):
        super().__init__(cfg, opts)
        self.base = opts["url"].rstrip("/")
        self.label = opts.get("name", self.base.replace("https://", ""))
        # Optional: a collection handle (e.g. "pokemon") so we page 1 collection, not the whole catalog.
        coll = (opts.get("collection") or "").strip("/ ")
        self.feed = f"{self.base}/collections/{coll}/products.json" if coll else f"{self.base}/products.json"

    @staticmethod
    def parse(base: str, label: str, products: list[dict], cfg) -> list[Observation]:
        out = []
        for p in products:
            title = p.get("title", "")
            ptype = f"{title} {p.get('product_type','')} {' '.join(p.get('tags', []))}"
            if not matches(cfg, ptype):
                continue
            url = f"{base}/products/{p.get('handle')}"
            variants = p.get("variants") or []
            available = any(v.get("available") for v in variants)
            price = None
            try:
                price = min(float(v["price"]) for v in variants if v.get("price"))
            except ValueError:
                pass
            out.append(Observation("shop", f"shop:{base}:{p.get('id')}", f"{label}: {title}", url,
                                   "in" if available else "out", price=price, store_name=label))
        return out

    def check(self) -> list[Observation]:
        obs, page = [], 1
        while page <= 8:
            try:
                data = self.get_json(self.feed, params={"limit": 250, "page": page})
            except Blocked:
                raise
            except Exception as e:  # noqa: BLE001
                self.last_err = f"could not read the product feed: {e}"[:200]
                break
            prods = data.get("products") or []
            obs.extend(self.parse(self.base, self.label, prods, self.cfg))
            if len(prods) < 250:
                break
            page += 1
        return obs
