"""Summarize the separate runs and indicate nondominated placements."""

import csv
from itertools import product
from math import sqrt
from pathlib import Path
from statistics import mean, median, stdev

RESULTS = Path(__file__).resolve().parents[1] / "results"
OPTIONS = list(product(("edge", "server"), ("float32", "int8")))


def read(filename):
    with (RESULTS / filename).open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def dominates(other, candidate):
    comparisons = [other[key] - candidate[key] for key in ("p95_ms", "mem_mb", "cpu")]
    comparisons.append(candidate["acc"] - other["acc"])
    return all(value <= 0 for value in comparisons) and any(value < 0 for value in comparisons)


def main():
    accuracy = {row["model"]: float(row["acc"]) for row in read("accuracy.csv")}
    measurements = read("inference.csv")
    options = []
    for place, model in OPTIONS:
        runs = [row for row in measurements if (row["place"], row["model"]) == (place, model)]
        if len(runs) != 3 or any(int(row["n"]) != 200 for row in runs):
            raise ValueError(f"Expected three runs of 200 regions for {place}/{model}.")
        p95 = [float(row["p95_ms"]) for row in runs]
        options.append({
            "place": place, "model": model, "acc": accuracy[model],
            "med_ms": mean(float(row["med_ms"]) for row in runs),
            "p95_ms": mean(p95), "p95_ci95_ms": 4.303 * stdev(p95) / sqrt(len(p95)),
            "mem_mb": median(float(row["mem_mb"]) for row in runs),
            "cpu": median(float(row["cpu"]) for row in runs),
        })
    rows = [
        {**{key: round(value, 4) if isinstance(value, float) else value
            for key, value in option.items()},
         "pareto": int(not any(dominates(other, option) for other in options))}
        for option in options
    ]
    with (RESULTS / "placement.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    for row in rows:
        print(row)


if __name__ == "__main__":
    main()
