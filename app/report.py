"""Restock pattern learning from the monitor's own history.

build()  -> human-readable lines for the weekly report / Patterns tab
learn()  -> drop windows the engine polls fast in, auto-derived from strong patterns
"""
from __future__ import annotations

import time
from collections import Counter, defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo

DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def _events(state, tz: str, days_back: int):
    zone = ZoneInfo(tz)
    by_label: dict[str, list[datetime]] = defaultdict(list)
    for ts, retailer, store_id, _title in state.restock_events(time.time() - days_back * 86400):
        by_label[f"{retailer} {store_id or 'online'}"].append(datetime.fromtimestamp(ts, zone))
    return by_label


def build(state, tz: str, days_back: int = 42) -> list[str]:
    by_label = _events(state, tz, days_back)
    if not by_label:
        return ["No in-stock events recorded yet. Give it a week or two."]
    total = sum(len(v) for v in by_label.values())
    lines = [f"Restock patterns, last {days_back} days ({total} in-stock events):"]
    for label, times in sorted(by_label.items(), key=lambda kv: -len(kv[1])):
        dow = Counter(DAYS[t.weekday()] for t in times)
        hrs = Counter(t.hour for t in times)
        top_day, n_day = dow.most_common(1)[0]
        top_hr, _ = hrs.most_common(1)[0]
        lines.append(f"- {label}: {len(times)} events; most often {top_day} ({int(100 * n_day / len(times))}%) around {top_hr:02d}:00")
    return lines


def learn(state, tz: str, days_back: int = 42, min_events: int = 3, min_share: float = 0.5) -> list[dict]:
    """Windows where a retailer restocks reliably: same weekday+hour for >= min_share of events."""
    zone_events: dict[str, list[datetime]] = defaultdict(list)
    for label, times in _events(state, tz, days_back).items():
        zone_events[label.split(" ")[0]].extend(times)   # group by retailer
    windows = []
    for retailer, times in zone_events.items():
        if len(times) < min_events:
            continue
        slots = Counter((t.weekday(), t.hour) for t in times)
        (dow, hr), n = slots.most_common(1)[0]
        if n >= min_events and n / len(times) >= min_share:
            start = "00:00" if hr == 0 else f"{hr - 1:02d}:45"
            end = "23:59" if hr == 23 else f"{hr + 1:02d}:15"
            windows.append({"name": f"learned: {retailer} {DAYS[dow]} ~{hr:02d}:00 ({n}/{len(times)})",
                            "days": [DAYS[dow]], "start": start, "end": end, "learned": True})
    return windows
