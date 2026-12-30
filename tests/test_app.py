import datetime as dt
import json
import os
import subprocess
import sys
import time
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import httpx
import pytest

from app import report
from app.config import DEFAULTS, check, matches
from app.engine import Engine, in_drop_window
from app.sources.base import Blocked, Source
from app.sources.bestbuy import BestBuySource
from app.sources.demo import CATALOG, STORES, DemoSource, seed_history
from app.sources.shopify import ShopifySource
from app.state import State

TZ = "America/Los_Angeles"
CFG = SimpleNamespace(
    keywords=["pokemon", "pokémon"], exclude_keywords=["sleeve"], zip="00000", radius_miles=25,
    poll={"idle_seconds": 60, "active_seconds": 5, "instore_seconds": 300, "instock_recheck_seconds": 300},
    drop_windows=[{"name": "WW", "days": ["Wed"], "start": "17:45", "end": "19:15"}])


@pytest.fixture
def state(tmp_path):
    return State(str(tmp_path / "s.db"))


@pytest.fixture
def engine(tmp_path, state):
    return Engine(str(tmp_path / "missing.yaml"), state)


def fake(handler):
    s = Source(CFG, {})
    s.client = httpx.Client(transport=httpx.MockTransport(handler))
    return s


def test_keyword_filter():
    assert matches(CFG, "Pokémon Elite Trainer Box")
    assert not matches(CFG, "Pokemon Card Sleeves")
    assert not matches(CFG, "Other Game Bundle")


def test_backs_off_when_rate_limited():
    s = fake(lambda r: httpx.Response(429, headers={"Retry-After": "120"}))
    with pytest.raises(Blocked):
        s.get_json("https://x.test/a")
    assert s.backoff_until > time.time() + 100


def test_in_stock_items_are_checked_less_often():
    s = Source(CFG, {})
    s.mark("a", "out")
    s.mark("b", "in")
    assert s.due("a") and not s.due("b")


def test_bestbuy_online_and_store():
    online = BestBuySource.parse_products({"products": [
        {"sku": "5", "name": "Pokemon Tin", "onlineAvailability": True, "salePrice": 24.99, "url": "https://bb.test/5"}]})
    assert (online[0].status, online[0].price) == ("in", 24.99)
    stores = {"stores": [{"storeId": "77", "name": "Sample", "products": [{"sku": "5"}]}]}
    assert BestBuySource.parse_stores(stores, {})[0].store_id == "77"


def test_bestbuy_store_sells_out_when_it_leaves_the_list():
    b = BestBuySource(CFG, {})
    found = b.parse_stores({"stores": [{"storeId": "77", "name": "Sample", "products": [{"sku": "5"}]}]}, {})
    assert b.sold_out(found) == []
    gone = b.sold_out([])
    assert [(o.store_id, o.status) for o in gone] == [("77", "out")]
    assert b.sold_out([]) == []


def test_shopify_feed():
    products = [
        {"id": 1, "title": "Pokemon ETB", "handle": "etb", "tags": [], "variants": [{"available": True, "price": "59.99"}]},
        {"id": 2, "title": "Pokemon Box", "handle": "bb", "tags": [], "variants": [{"available": False, "price": "150"}]},
        {"id": 3, "title": "Card Sleeves", "handle": "s", "tags": ["pokemon"], "variants": [{"available": True, "price": "9"}]}]
    obs = ShopifySource.parse("https://shop.test", "Shop", products, CFG)
    assert [(o.status, o.price) for o in obs] == [("in", 59.99), ("out", 150.0)]


def test_shopify_reports_an_unreadable_feed():
    s = ShopifySource(CFG, {"url": "https://shop.test"})
    s.client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text="<html>oops")))
    assert s.check() == []
    assert "could not read" in s.last_err


@pytest.mark.parametrize("bad", [
    {"poll": 5}, {"shops": "x"}, {"shops": ["x"]}, {"shops": [{"url": "javascript:alert(1)"}]}, {"sources": None},
    {"sources": {"bestbuy": None}}, {"timezone": "Mars/One"}, {"drop_windows": [{"days": ["Mon"]}]},
    {"drop_windows": [{"days": ["Mon"], "start": "9", "end": "10:00"}]}])
def test_bad_settings_are_rejected(bad):
    assert check(DEFAULTS) == ""
    assert check({**DEFAULTS, **bad})


def test_state_only_records_changes(state):
    for _ in range(50):
        state.observe("k", "demo", "", "ETB", "u", "out")
    assert state.db.execute("SELECT COUNT(*) FROM history").fetchone()[0] == 1
    tr = state.observe("k", "demo", "", "ETB", "u", "in", qty=2)
    assert (tr.was, tr.now) == ("out", "in")


def obs(status, qty=1):
    return SimpleNamespace(key="k", retailer="demo", title="ETB", url="u", store_id="1", store_name="A",
                           status=status, qty=qty, price=None, note="", instore=True)


def test_restock_alerts_once_then_cools_down(engine, state):
    engine.ingest([obs("in")], quiet=True)
    assert state.alerts() == []                    # first scan is only a baseline
    for status in ("out", "in", "out", "in"):
        engine.ingest([obs(status)], quiet=False)
    assert len(state.alerts()) == 1                # second flip is inside the cooldown
    engine.ingest([obs("out")], quiet=False)
    engine.ingest([obs("in", qty=5)], quiet=False)
    assert len(state.alerts()) == 2                # more stock than last time gets through


def test_drop_window():
    tz = ZoneInfo(TZ)
    assert in_drop_window(CFG, dt.datetime(2026, 9, 30, 18, 0, tzinfo=tz)) == "WW"
    assert in_drop_window(CFG, dt.datetime(2026, 10, 1, 18, 0, tzinfo=tz)) is None


def test_learns_weekly_pattern(state):
    now = dt.datetime.now(ZoneInfo(TZ))
    thu = (now - dt.timedelta(days=(now.weekday() - 3) % 7 + 7)).replace(hour=8, minute=5)
    for i in range(4):
        state.add_history((thu - dt.timedelta(days=7 * i)).timestamp(), f"k{i}", "demo", "1", "ETB", "in")
    w = report.learn(state, TZ)
    assert [(x["days"], x["start"], x["end"]) for x in w] == [(["Thu"], "07:45", "09:15")]


def test_demo_source_makes_no_requests(state):
    d = DemoSource(CFG, {"seed": 1})
    first = {o.key: o.status for o in d.check()}
    second = {o.key: o.status for o in d.check()}
    assert len(first) == len(CATALOG) * len(STORES)
    assert sum(first[k] != second[k] for k in first) == 1
    assert d.requests == 0
    seed_history(state)
    n = len(state.restock_events(0))
    seed_history(state)
    assert len(state.restock_events(0)) == n > 0


def test_api_in_demo_mode(tmp_path):
    code = """
import json
from fastapi.testclient import TestClient
from app.web import app
import time
with TestClient(app) as c:
    time.sleep(1)
    print(json.dumps({"home": c.get("/").status_code, "items": len(c.get("/api/items").json()),
      "demo": c.get("/api/status").json()["demo"], "bad_zip": c.post("/api/config", json={"zip": "12"}).status_code}))
"""
    env = {**os.environ, "DEMO": "1", "CONFIG": str(tmp_path / "c.yaml"), "STATE_DB": str(tmp_path / "s.db")}
    r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout.splitlines()[-1]) == {"home": 200, "items": 12, "demo": True, "bad_zip": 400}
