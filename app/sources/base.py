"""Common source plumbing.

Efficiency features every source gets for free:
  - one persistent HTTP client per source (keep-alive, HTTP/2 when available)
  - automatic exponential backoff when a retailer answers 403/429/503
  - conditional GETs (ETag / If-Modified-Since) so unchanged pages cost ~0 bytes
  - state-aware scheduling: items already IN stock are rechecked slowly;
    only OUT items (the ones waiting to flip) are polled at full speed
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass

import httpx

USER_AGENT = "PokeStock/1.0 (personal stock monitor)"


class Blocked(Exception):
    """Retailer is rate-limiting us. The worker sleeps until `backoff_until`."""


@dataclass
class Observation:
    retailer: str
    key: str
    title: str
    url: str
    status: str            # 'in' | 'out'
    store_id: str = ""     # '' for online
    store_name: str = ""
    qty: int | None = None
    price: float | None = None
    note: str = ""
    instore: bool = False


class Source:
    name = "base"
    instore = False        # True -> runs on the slow (instore_seconds) cadence

    def __init__(self, cfg, opts: dict):
        self.cfg = cfg
        self.opts = opts or {}
        self.log = logging.getLogger(self.name)
        self.backoff = 0.0
        self.backoff_until = 0.0
        self.last_ok = 0.0
        self.last_err = ""
        self.requests = 0
        self._next: dict[str, float] = {}       # key -> earliest next check
        self._etag: dict[str, tuple[str, str]] = {}
        headers = {
            "User-Agent": USER_AGENT,
            "Accept": "application/json, text/html;q=0.9, */*;q=0.8",
        }
        try:
            self.client = httpx.Client(timeout=15, follow_redirects=True, headers=headers, http2=True)
        except ImportError:
            self.client = httpx.Client(timeout=15, follow_redirects=True, headers=headers)

    # ---- HTTP with backoff ----
    def _req(self, method: str, url: str, **kw) -> httpx.Response:
        self.requests += 1
        try:
            r = self.client.request(method, url, **kw)
        except httpx.HTTPError as e:
            self.last_err = f"{url.split('/')[2]}: {type(e).__name__} {e}"[:200]
            raise
        if r.status_code in (403, 429, 503):
            self.backoff = min(max(self.backoff * 2, 30.0), 1800.0)
            ra = r.headers.get("Retry-After", "")
            if ra.isdigit():
                self.backoff = max(self.backoff, float(ra))
            self.backoff_until = time.time() + self.backoff
            raise Blocked(f"{r.status_code} from {url.split('/')[2]}; backing off {int(self.backoff)}s")
        self.backoff = 0.0
        self.last_ok = time.time()
        if r.status_code < 400:
            self.last_err = ""
        return r

    def get_json(self, url: str, **kw):
        r = self._req("GET", url, **kw)
        r.raise_for_status()
        return r.json()

    def get_text(self, url: str, **kw) -> str:
        r = self._req("GET", url, **kw)
        r.raise_for_status()
        return r.text

    def get_text_if_changed(self, url: str, **kw) -> str | None:
        """Conditional GET. Returns None when the server says the page is unchanged (304)."""
        headers = dict(kw.pop("headers", {}) or {})
        et = self._etag.get(url)
        if et:
            if et[0]:
                headers["If-None-Match"] = et[0]
            if et[1]:
                headers["If-Modified-Since"] = et[1]
        r = self._req("GET", url, headers=headers, **kw)
        if r.status_code == 304:
            return None
        r.raise_for_status()
        self._etag[url] = (r.headers.get("ETag", ""), r.headers.get("Last-Modified", ""))
        return r.text

    # ---- state-aware scheduling ----
    def due(self, key: str) -> bool:
        return time.time() >= self._next.get(key, 0.0)

    def mark(self, key: str, status: str) -> None:
        """IN-stock items are rechecked slowly; OUT items stay hot."""
        slow = float(self.cfg.poll.get("instock_recheck_seconds", 300))
        self._next[key] = time.time() + (slow if status == "in" else 0.0)

    def check(self) -> list[Observation]:  # pragma: no cover
        raise NotImplementedError

    @staticmethod
    def status_from_flag(in_stock: bool) -> str:
        return "in" if in_stock else "out"


def chunks(seq, n):
    seq = list(seq)
    for i in range(0, len(seq), n):
        yield seq[i:i + n]
