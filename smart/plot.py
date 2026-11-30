"""Plot latency and loss versus the measured sensor publication rate."""

import argparse
import csv
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=ROOT / "results" / "load.csv")
    parser.add_argument("--output", type=Path, default=ROOT / "results" / "latency.png")
    parser.add_argument("--title", default="Розумна теплиця")
    parser.add_argument("--capacity", type=float, help="Measured threshold in msg/s, if observed")
    args = parser.parse_args()
    with args.input.open(encoding="utf-8", newline="") as stream:
        rows = sorted(csv.DictReader(stream), key=lambda row: float(row["rate"]))
    if not rows:
        raise ValueError("No measured rows to plot")

    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 11})
    fig, (latency, loss) = plt.subplots(2, 1, sharex=True, figsize=(8.4, 6.1),
                                       constrained_layout=True)
    fig.suptitle(args.title, fontsize=15, x=0.06, ha="left", fontweight="bold")
    rates = [float(row["rate"]) for row in rows]
    for field, label, color, marker in [
        ("lat_mean_ms", "Середня", "#22684d", "o"),
        ("lat_p95_ms", "95-й процентиль", "#1d426c", "s"),
    ]:
        latency.plot(rates, [float(row[field] or "nan") for row in rows],
                     label=label, color=color, marker=marker, lw=2)
    latency.set_ylabel("Затримка, мс")
    latency.set_yscale("symlog", linthresh=50)
    latency.set_yticks([0, 25, 50, 100, 500, 1000, 5000])
    latency.set_yticklabels(["0", "25", "50", "100", "500", "1000", "5000"])
    loss.plot(rates, [100 * float(row["loss"]) for row in rows], "^-",
              color="#934814", lw=2)
    loss.set(ylabel="Втрати, %", xlabel="Інтенсивність, повідомлень/с")
    if not any(float(row["loss"]) for row in rows):
        loss.set_ylim(-0.02, 0.25)
    for ax in (latency, loss):
        ax.grid(axis="y", color="#ced8d2", alpha=0.7)
        ax.spines[["top", "right"]].set_visible(False)
        if args.capacity is not None:
            label = f"Θ ≈ {args.capacity:.0f} повід./с" if ax is latency else None
            ax.axvline(args.capacity, ls="--", color="#666666", lw=1, label=label)
    latency.legend(frameon=False)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(args.output, dpi=160, bbox_inches="tight", facecolor="white")


if __name__ == "__main__":
    main()
