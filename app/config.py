"""Load, validate, and save config.yaml. Editable from the web UI."""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Any
from zoneinfo import ZoneInfo

import yaml

DEFAULTS: dict[str, Any] = {
    "discord_webhook": "",
    "ntfy_topic": "",
    "ntfy_server": "https://ntfy.sh",
    "alert_cooldown_seconds": 600,
    "auto_windows": True,
    "zip": "",
    "radius_miles": 25,
    "timezone": "America/Los_Angeles",
    "keywords": ["pokemon", "pokémon"],
    "exclude_keywords": ["sleeve", "plush", "binder", "playmat", "deck box", "figure", "graded", "psa"],
    "poll": {"idle_seconds": 60, "active_seconds": 5, "instore_seconds": 300, "instock_recheck_seconds": 300},
    "drop_windows": [],
    "alert_on_sellout": False,
    "report_day": "Sun",
    "report_hour": 9,
    "sources": {
        "bestbuy": {"enabled": True, "api_key": "", "skus": []},
    },
    "shops": [],
}


@dataclass
class Config:
    discord_webhook: str
    zip: str
    radius_miles: int
    keywords: list[str]
    exclude_keywords: list[str]
    poll: dict[str, Any]
    drop_windows: list[dict[str, Any]]
    sources: dict[str, Any]
    shops: list[dict[str, Any]]
    timezone: str = "America/Los_Angeles"
    raw: dict[str, Any] = field(default_factory=dict)


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def read_raw(path: str) -> dict[str, Any]:
    raw: dict[str, Any] = {}
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}
    raw = _merge(DEFAULTS, raw)
    if os.environ.get("DISCORD_WEBHOOK"):
        raw["discord_webhook"] = os.environ["DISCORD_WEBHOOK"]
    return raw


def write_raw(path: str, raw: dict[str, Any]) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        yaml.safe_dump(raw, fh, allow_unicode=True, sort_keys=False)
    os.replace(tmp, path)


def from_raw(raw: dict[str, Any]) -> Config:
    return Config(
        discord_webhook=raw.get("discord_webhook") or "",
        zip=str(raw.get("zip", "")).strip(),
        radius_miles=int(raw.get("radius_miles", 25)),
        keywords=[k.lower() for k in raw.get("keywords", [])] or ["pokemon"],
        exclude_keywords=[k.lower() for k in raw.get("exclude_keywords", [])],
        poll=raw["poll"],
        drop_windows=raw.get("drop_windows") or [],
        sources=raw.get("sources") or {},
        shops=raw.get("shops") or [],
        timezone=raw.get("timezone", "America/Los_Angeles"),
        raw=raw,
    )


def load(path: str) -> Config:
    return from_raw(read_raw(path))


def check(raw: dict[str, Any]) -> str:
    """Return what is wrong with the settings, or an empty string if they are fine.
    Runs before saving, so a bad value can't stop the app from starting next time."""
    for k, default in DEFAULTS.items():
        want = (int, float) if type(default) is int else type(default)
        if not isinstance(raw.get(k), want):
            return f"{k} has the wrong type"
    if not isinstance(raw["sources"].get("bestbuy"), dict):
        return "sources.bestbuy has the wrong type"
    if not all(isinstance(s, dict) for s in raw["shops"]):
        return "each shop needs a name and url"
    if any(s.get("url") and not str(s["url"]).startswith(("http://", "https://")) for s in raw["shops"]):
        return "shop addresses must start with http:// or https://"
    for w in raw["drop_windows"]:
        if not isinstance(w, dict) or not isinstance(w.get("days", []), list):
            return "each drop window needs days, start and end"
        try:
            for t in (w.get("start"), w.get("end")):
                if len(t) != 5:
                    raise ValueError
                time.strptime(t, "%H:%M")
        except (TypeError, ValueError):
            return "drop window times must look like 09:00"
    try:
        ZoneInfo(raw["timezone"])
    except (ValueError, OSError, KeyError):
        return "unknown timezone"
    return ""


def matches(cfg: Config, title: str) -> bool:
    t = (title or "").lower()
    if not any(k in t for k in cfg.keywords):
        return False
    return not any(x in t for x in cfg.exclude_keywords)
