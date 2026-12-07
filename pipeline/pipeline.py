"""Normalize a plant video, render the ROI, and measure four codec variants."""

import argparse
import csv
import re
import subprocess
import sys
import time
from pathlib import Path

import cv2
from imageio_ffmpeg import get_ffmpeg_exe

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
SOURCE = DATA / "source.mp4"
REFERENCE = DATA / "reference.mkv"
AI_REFERENCE = DATA / "reference-ai.mp4"
RESULT = ROOT / "results" / "encoding.csv"
WIDTH, HEIGHT, SOURCE_FPS, FPS, DURATION = 1280, 720, 30, 15, 60
VARIANTS = [("H.264", "libx264", 1000), ("H.264", "libx264", 2000),
            ("AV1", "libaom-av1", 1000), ("AV1", "libaom-av1", 2000)]


def ffmpeg(*args, capture=False):
    return subprocess.run(
        [get_ffmpeg_exe(), "-hide_banner", "-nostdin", "-y", *map(str, args)],
        check=True, capture_output=capture, text=True,
    )


def normalize(raw):
    DATA.mkdir(exist_ok=True)
    ffmpeg("-loglevel", "error", "-i", raw, "-map", "0:v:0", "-t", DURATION,
           "-vf", "scale=-2:'min(1080,ih)',fps=30,format=yuv420p",
           "-c:v", "libx264", "-crf", 18, "-preset", "medium", "-an", SOURCE)


def transform(frame):
    """Keep the central growing area, preserving aspect ratio before scaling."""
    h, w = frame.shape[:2]
    roi_w = min(int(w * 0.84), int(h * 0.84 * WIDTH / HEIGHT))
    roi_h = round(roi_w * HEIGHT / WIDTH)
    x, y = (w - roi_w) // 2, (h - roi_h) // 2
    roi = frame[y:y + roi_h, x:x + roi_w]
    interp = cv2.INTER_AREA if roi_w > WIDTH else cv2.INTER_CUBIC
    return cv2.resize(roi, (WIDTH, HEIGHT), interpolation=interp)


def make_reference(reference=REFERENCE, overlay=None):
    cap = cv2.VideoCapture(str(SOURCE))
    if not cap.isOpened():
        raise ValueError(f"Cannot open {SOURCE}")
    if abs(cap.get(cv2.CAP_PROP_FPS) - SOURCE_FPS) > 0.1:
        cap.release()
        raise ValueError("Normalize the input to 30 fps before processing.")

    temp = reference.with_suffix(f".partial{reference.suffix}")
    codec = ["-c:v", "ffv1"] if overlay is None else [
        "-c:v", "libx264", "-preset", "fast", "-crf", "18", "-movflags", "+faststart",
    ]
    proc = subprocess.Popen(
        [get_ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y",
         "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{WIDTH}x{HEIGHT}",
         "-r", str(FPS), "-i", "pipe:0", "-an", *codec,
         "-pix_fmt", "yuv420p", str(temp)],
        stdin=subprocess.PIPE,
    )
    written = 0
    try:
        with proc.stdin:
            for index in range(DURATION * SOURCE_FPS):
                ok, frame = cap.read()
                if not ok:
                    break
                if index % (SOURCE_FPS // FPS) == 0:
                    rendered = transform(frame)
                    if overlay is not None:
                        overlay(frame, rendered, index)
                    proc.stdin.write(rendered.tobytes())
                    written += 1
    finally:
        cap.release()
        returncode = proc.wait()
    if returncode or written != DURATION * FPS:
        temp.unlink(missing_ok=True)
        raise RuntimeError(f"The 60 s reference needs 900 frames. Wrote {written}.")
    temp.replace(reference)


def make_ai_reference(model):
    sys.path.insert(0, str(ROOT))
    from ai.detect import Detector, crop

    detector = Detector(model)
    rows = []
    label = 0

    def overlay(raw, rendered, index):
        nonlocal label
        tick = index * 2 // SOURCE_FPS
        if tick == len(rows):
            start = time.perf_counter()
            label, _ = detector(crop(raw))
            frame_ms = (time.perf_counter() - start) * 1000
            rows.append((round(index / SOURCE_FPS, 3), label, round(frame_ms, 3)))
        message = f"Plant: {'present' if label else 'absent'}"
        cv2.rectangle(rendered, (24, 24), (318, 76), (20, 27, 25), cv2.FILLED)
        cv2.putText(rendered, message, (38, 59), cv2.FONT_HERSHEY_SIMPLEX, 0.9,
                    (240, 249, 240), 2, cv2.LINE_AA)

    make_reference(AI_REFERENCE, overlay)
    result = ROOT / "results/people.csv"
    result.parent.mkdir(exist_ok=True)
    with result.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("t_s", "people", "frame_ms"))
        writer.writerows(rows)
    print(f"{len(rows)} samples in {result}. Annotated video: {AI_REFERENCE}")


def encode(codec, kbps, output):
    rate = f"{kbps}k"
    if codec == "libx264":
        options = ["-preset", "medium", "-maxrate", f"{round(kbps * 1.1)}k"]
    else:
        options = ["-usage", "realtime", "-cpu-used", "8", "-threads", "6",
                   "-row-mt", "1", "-tiles", "2x1", "-minrate", rate, "-maxrate", rate]
    start = time.perf_counter()
    ffmpeg("-loglevel", "error", "-i", REFERENCE, "-map", "0:v:0",
           "-c:v", codec, *options, "-b:v", rate, "-bufsize", f"{2 * kbps}k",
           "-pix_fmt", "yuv420p", "-an", output)
    return time.perf_counter() - start


def compare(output):
    graph = (
        f"[0:v]settb=AVTB,setpts=N/({FPS}*TB),split=2[a][b];"
        f"[1:v]settb=AVTB,setpts=N/({FPS}*TB),split=2[c][d];"
        "[a][c]psnr=shortest=1[p];[b][d]ssim=shortest=1[s]"
    )
    run = ffmpeg("-i", output, "-i", REFERENCE, "-filter_complex", graph,
                 "-map", "[p]", "-map", "[s]", "-f", "null", "-", capture=True)
    psnr = re.search(r"average:([\d.]+|inf)", run.stderr)
    ssim = re.search(r"All:([\d.]+)", run.stderr)
    if not psnr or not ssim:
        raise RuntimeError(f"No quality metrics for {output}")
    return round(float(psnr[1]), 3), round(float(ssim[1]), 6)


def measure():
    out_dir = DATA / "out"
    out_dir.mkdir(exist_ok=True)
    RESULT.parent.mkdir(exist_ok=True)
    raw_kbps = WIDTH * HEIGHT * FPS * 12 / 1000
    rows = []
    for codec, encoder, kbps in VARIANTS:
        output = out_dir / f"{encoder}-{kbps}.mp4"
        seconds = encode(encoder, kbps, output)
        psnr, ssim = compare(output)
        size = output.stat().st_size
        actual = size * 8 / DURATION / 1000
        row = {
            "variant": f"{codec}-{kbps}", "codec": codec, "target_kbps": kbps,
            "size_kb": round(size / 1024, 2), "actual_kbps": round(actual, 2),
            "compression": round(raw_kbps / actual, 2), "encode_s": round(seconds, 3),
            "psnr_db": psnr, "ssim": ssim,
        }
        print(row, flush=True)
        rows.append(row)
    with RESULT.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, help="Normalize this video before processing.")
    parser.add_argument("--reference-only", action="store_true")
    parser.add_argument("--reuse-reference", action="store_true")
    parser.add_argument("--ffmpeg-path", action="store_true")
    parser.add_argument("--ai", action="store_true", help="Render the annotated Lab 4 video.")
    parser.add_argument("--ai-model", choices=("int8", "float32"), default="float32")
    args = parser.parse_args()
    if args.ffmpeg_path:
        print(get_ffmpeg_exe())
        return
    if args.input:
        normalize(args.input)
    if args.ai:
        if args.reuse_reference:
            parser.error("--ai processes the source and cannot use --reuse-reference.")
        make_ai_reference(args.ai_model)
        return
    if not args.reuse_reference:
        make_reference()
    if not args.reference_only:
        measure()


if __name__ == "__main__":
    main()
