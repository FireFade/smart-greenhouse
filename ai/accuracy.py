"""Save the 30 verification regions or score both models on the manual labels."""

import csv

import cv2

from detect import DATA, EVAL, MODELS, ROOT, Detector, read_regions

LABELS = ROOT / "results/labels.csv"
OUT = ROOT / "results/accuracy.csv"


def main():
    frames = read_regions(EVAL)
    ids = [f"{i:02d}" for i in range(len(frames))]
    if not LABELS.exists():
        folder = DATA / "eval"
        folder.mkdir(parents=True, exist_ok=True)
        LABELS.parent.mkdir(exist_ok=True)
        for name, frame in zip(ids, frames):
            if not cv2.imwrite(str(folder / f"{name}.jpg"), frame):
                raise OSError(f"Could not save evaluation crop {name}")
        with LABELS.open("w", encoding="utf-8", newline="") as stream:
            csv.writer(stream).writerows([["frame", "people"], *[(name, "") for name in ids]])
        print(f"Review the crops in {folder}, then fill {LABELS}. Use 0 or 1.")
        return

    with LABELS.open(encoding="utf-8", newline="") as stream:
        entries = list(csv.DictReader(stream))
    if [row["frame"] for row in entries] != ids or any(
        row["people"] not in {"0", "1"} for row in entries
    ):
        raise ValueError("Expected one manual label, 0 or 1, for every frame in order.")
    truth = [int(row["people"]) for row in entries]
    predictions = {}
    for model in MODELS:
        det = Detector(model)
        predictions[model] = [det(frame)[0] for frame in frames]
    rows = []
    for model, predicted in predictions.items():
        errors = [abs(value - label) for value, label in zip(predicted, truth)]
        matches = sum(a == b for a, b in zip(predicted, predictions["float32"]))
        rows.append({
            "model": model, "frames": len(truth),
            "acc": round(1 - sum(errors) / len(truth), 4),
            "mae": round(sum(errors) / len(truth), 4),
            "agree": round(matches / len(truth), 4),
        })
        print(rows[-1])
    with OUT.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    main()
