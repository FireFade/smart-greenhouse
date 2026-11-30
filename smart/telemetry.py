"""Shared topic and payload definitions for the greenhouse telemetry."""

import json
import math
import os
import sqlite3
from pathlib import Path

SITE = "greenhouse/g01"
TELEMETRY = f"{SITE}/+/tele"
DEVICES = {
    "soil-01": ("soil_moisture", "%", 43.0, 6.0, 0.5, 0, 100),
    "air-01": ("air_temperature", "Cel", 24.0, 3.5, 0.2, -40, 80),
    "light-01": ("illuminance", "lx", 8500.0, 4300.0, 0.1, 0, 200000),
}


def database(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=15)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def readiness(ready):
    name = os.environ.get("READY_FILE")
    if name:
        path = Path(name)
        if ready:
            path.touch()
        else:
            path.unlink(missing_ok=True)


def decode(topic, body):
    item = json.loads(body)
    if not isinstance(item, dict):
        raise ValueError("expected JSON object")
    dev = item.get("dev")
    if not isinstance(dev, str) or dev not in DEVICES or topic != f"{SITE}/{dev}/tele":
        raise ValueError("unknown or mismatched dev/topic")
    for field in ("boot", "seq", "ts"):
        if type(item.get(field)) is not int or item[field] < 1 or item[field] >= 2**63:
            raise ValueError(f"invalid {field}")
    metric, unit, _, _, _, minimum, maximum = DEVICES[dev]
    if (item.get("metric"), item.get("unit")) != (metric, unit):
        raise ValueError("unexpected metric or unit")
    number = item.get("value")
    if type(number) not in (int, float) or not minimum <= number <= maximum or not math.isfinite(number):
        raise ValueError("invalid sensor value")
    return item
