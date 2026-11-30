"""Summarize per-boot delivery and latency from the collector SQLite database."""

import argparse
import csv
import json
import math
import os
import sqlite3
import statistics
import sys
from pathlib import Path

COLUMNS = ["boot", "rate", "sent", "received", "loss", "late", "dup",
           "lat_mean_ms", "lat_p95_ms", "lat_max_ms"]


def summarize(db, plan):
    boots = {r[0] for r in db.execute("SELECT DISTINCT boot FROM readings")} | plan.keys()
    for boot in sorted(boots):
        coverage = db.execute(
            "SELECT MIN(seq), MAX(seq) FROM readings WHERE boot=? GROUP BY dev", (boot,)
        )
        inferred = sum(last - first + 1 for first, last in coverage)
        first_ts, last_ts = db.execute(
            "SELECT MIN(ts), MAX(ts) FROM readings WHERE boot=?", (boot,)
        ).fetchone()
        latencies = sorted(r[0] for r in db.execute(
            "SELECT rx_ms-ts FROM readings WHERE boot=?", (boot,)
        ))
        anomalies = dict(db.execute(
            "SELECT kind, COUNT(*) FROM anomalies WHERE boot=? GROUP BY kind", (boot,)
        ))
        sent = sum(plan[boot]["counts"].values()) if boot in plan else inferred
        elapsed = (plan[boot]["seconds"] if boot in plan
                   else ((last_ts or 0) - (first_ts or 0)) / 1000)
        received = len(latencies)
        p95 = latencies[math.ceil(0.95 * received) - 1] if received else None
        yield [boot, round(sent / elapsed, 2) if elapsed > 0 else 0, sent,
               received, round((sent - received) / sent, 6) if sent else 0,
               anomalies.get("late", 0), anomalies.get("dup", 0),
               round(statistics.mean(latencies), 2) if received else None, p95,
               latencies[-1] if received else None]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path,
                        default=Path(os.getenv("READINGS_DB", "data/readings.sqlite")))
    parser.add_argument("--plan", type=Path, help="SENSOR_SUMMARY lines from the experiment")
    parser.add_argument("--csv", action="store_true")
    args = parser.parse_args()
    plan = {}
    if args.plan:
        for line in args.plan.read_text(encoding="utf-8").splitlines():
            if "SENSOR_SUMMARY " in line:
                item = json.loads(line.split("SENSOR_SUMMARY ", 1)[1])
                plan[item["boot"]] = item
    with sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True) as db:
        rows = list(summarize(db, plan))
    if args.csv:
        writer = csv.writer(sys.stdout, lineterminator="\n")
        writer.writerow(COLUMNS)
        writer.writerows(rows)
    else:
        print("\t".join(COLUMNS))
        for row in rows:
            print("\t".join(str(cell) for cell in row))


if __name__ == "__main__":
    main()
