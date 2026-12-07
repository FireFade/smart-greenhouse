"""Measure the detector locally or in a separate HTTP server process."""

import argparse
import csv
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import statistics
import subprocess
import sys
from time import perf_counter
from urllib.request import Request, urlopen

import cv2
import numpy as np
import psutil

from detect import MODELS, ROOT, Detector, sample

N, WARMUP = 200, 20
OUT = ROOT / "results/inference.csv"
FIELDS = ("place", "model", "threads", "n", "pre_ms", "model_ms", "post_ms",
          "net_ms", "med_ms", "p95_ms", "mem_mb", "cpu", "frame_kb")


def stages(detector, frame):
    start = perf_counter()
    tensor = detector.pre(frame)
    prepared = perf_counter()
    output = detector.infer(tensor)
    inferred = perf_counter()
    label, _ = detector.post(output)
    return [(prepared - start) * 1000, (inferred - prepared) * 1000,
            (perf_counter() - inferred) * 1000, label]


def serve(model, threads):
    detector = None

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            nonlocal detector
            if self.path != "/infer":
                self.send_error(404)
                return
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= 2_000_000:
                self.send_error(400)
                return
            jpeg = self.rfile.read(size)
            if detector is None:
                detector = Detector(model, threads)
            start = perf_counter()
            frame = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
            decode = (perf_counter() - start) * 1000
            if frame is None:
                self.send_error(400)
                return
            body = json.dumps([decode, *stages(detector, frame)]).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        print(json.dumps({"port": server.server_port, "pid": os.getpid()}), flush=True)
        server.serve_forever()


def local_request(detector, frame):
    pre, infer, post, _ = stages(detector, frame)
    return pre, infer, post, 0.0, pre + infer + post, 0.0


def remote_request(port, frame, kbps, rtt):
    start = perf_counter()
    ok, encoded = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
    if not ok:
        raise ValueError("Could not encode upload frame.")
    payload = encoded.tobytes()
    encoded_at = perf_counter()
    request = Request(f"http://127.0.0.1:{port}/infer", data=payload,
                      headers={"Content-Type": "image/jpeg"})
    with urlopen(request, timeout=15) as response:
        decode, pre, infer, post, _ = json.load(response)
    passed = (perf_counter() - encoded_at) * 1000
    transport = max(0, passed - decode - pre - infer - post)
    transfer = len(payload) * 8 / kbps + rtt
    prep = pre + decode + (encoded_at - start) * 1000
    net = transport + transfer
    return prep, infer, post, net, prep + infer + post + net, len(payload) / 1000


def cpu_seconds(proc):
    times = proc.cpu_times()
    return times.user + times.system


def measure(place, model, threads, kbps, rtt, frames):
    worker = None
    remote = None
    try:
        if place == "server":
            worker = subprocess.Popen(
                [sys.executable, __file__, "_serve", model, "--threads", str(threads)],
                stdout=subprocess.PIPE, text=True,
            )
            line = worker.stdout.readline()
            if not line:
                raise RuntimeError("The benchmark server failed to start.")
            address = json.loads(line)
            remote = psutil.Process(address["pid"])
        proc = remote or psutil.Process()
        baseline = proc.memory_info().rss

        if remote is None:
            detector = Detector(model, threads)

            def request(frame):
                return local_request(detector, frame)
        else:
            def request(frame):
                return remote_request(address["port"], frame, kbps, rtt)

        peak = baseline
        for frame in frames[:WARMUP]:
            request(frame)
            peak = max(peak, proc.memory_info().rss)

        cpu_before = cpu_seconds(proc)
        start = perf_counter()
        rows = [request(frames[i % len(frames)]) for i in range(N)]
        elapsed = perf_counter() - start
        cpu = (cpu_seconds(proc) - cpu_before) / elapsed
    finally:
        # On Windows the venv executable can spawn a separate Python process.
        if remote is not None and worker.pid != remote.pid:
            try:
                remote.terminate()
            except psutil.NoSuchProcess:
                pass
        if worker is not None:
            worker.terminate()
            worker.communicate(timeout=10)

    pre, inference, post, net, total, size = zip(*rows)
    metrics = [
        *(statistics.median(series) for series in (pre, inference, post, net, total)),
        float(np.percentile(total, 95)), (peak - baseline) / 1_000_000,
        cpu, statistics.median(size),
    ]
    return [place, model, threads, N, *(round(value, 4) for value in metrics)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("place", choices=["edge", "server", "_serve"])
    parser.add_argument("model", choices=MODELS)
    parser.add_argument("--threads", type=int)
    parser.add_argument("--output", type=type(OUT), default=OUT)
    parser.add_argument("--shift", type=float, default=0.5)
    args = parser.parse_args()
    cv2.setNumThreads(1)
    threads = args.threads
    if threads is None:
        threads = (int(os.environ.get("EDGE_THREADS", "1")) if args.place == "edge"
                   else psutil.cpu_count(logical=False) or 1)
    if threads < 1:
        parser.error("Expected a positive thread count.")
    if args.place == "_serve":
        serve(args.model, threads)
        return
    kbps = float(os.environ.get("UPLINK_KBPS", "1000"))
    rtt = float(os.environ.get("RTT_MS", "20"))
    if kbps <= 0 or rtt < 0:
        parser.error("Expected positive UPLINK_KBPS and nonnegative RTT_MS.")
    row = measure(args.place, args.model, threads, kbps, rtt, sample(50, args.shift))
    args.output.parent.mkdir(exist_ok=True, parents=True)
    new = not args.output.exists() or args.output.stat().st_size == 0
    with args.output.open("a", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        if new:
            writer.writerow(FIELDS)
        writer.writerow(row)
    print(dict(zip(FIELDS, row)))


if __name__ == "__main__":
    main()
