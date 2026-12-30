"""Web UI + JSON API."""
from __future__ import annotations

import logging
import os

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

from . import config as cfgmod
from . import report
from .engine import Engine
from .state import State

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")

CONFIG = os.environ.get("CONFIG", "config.yaml")
STATE_DB = os.environ.get("STATE_DB", "data/state.db")
STATIC = os.path.join(os.path.dirname(__file__), "static")

os.makedirs(os.path.dirname(STATE_DB) or ".", exist_ok=True)
if not os.path.exists(CONFIG):
    cfgmod.write_raw(CONFIG, cfgmod.DEFAULTS)

state = State(STATE_DB)
engine = Engine(CONFIG, state)
app = FastAPI(title="PokéStock")


@app.on_event("startup")
def _start():
    engine.start()


@app.get("/")
def index():
    return FileResponse(os.path.join(STATIC, "index.html"))


@app.get("/api/status")
def status():
    return engine.status()


@app.get("/api/items")
def items():
    return state.items()


@app.get("/api/alerts")
def alerts():
    return state.alerts()


@app.get("/api/report")
def get_report():
    return {"lines": report.build(state, engine.cfg.timezone), "learned": engine.learned}


@app.get("/api/config")
def get_config():
    return cfgmod.read_raw(CONFIG)


@app.post("/api/config")
def set_config(body: dict):
    raw = cfgmod.read_raw(CONFIG)
    for k in cfgmod.DEFAULTS:
        if k in body:
            raw[k] = body[k]
    problem = cfgmod.check(raw)
    if problem:
        raise HTTPException(400, problem)
    zip_ = str(raw.get("zip", "")).strip()
    if zip_ and not (zip_.isdigit() and len(zip_) == 5):
        raise HTTPException(400, "ZIP must be 5 digits")
    try:
        raw["radius_miles"] = max(1, min(100, int(raw.get("radius_miles", 25))))
        for k in ("idle_seconds", "active_seconds", "instore_seconds", "instock_recheck_seconds"):
            raw["poll"][k] = max(2, int(raw["poll"].get(k, cfgmod.DEFAULTS["poll"][k])))
    except (TypeError, ValueError):
        raise HTTPException(400, "Radius and polling values must be numbers")
    cfgmod.write_raw(CONFIG, raw)
    engine.reload()
    return {"ok": True}


@app.post("/api/scan")
def scan():
    engine.scan_now()
    return {"ok": True}


@app.post("/api/test-alert")
def test_alert():
    return {"ok": engine.test_alert()}
