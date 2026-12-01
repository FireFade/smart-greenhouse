"""Serve the greenhouse player and pace HLS downloads on localhost."""

import argparse
import re
import threading
import time
from collections import OrderedDict
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
PROFILES = {"П1": (10000, 2000, 20), "П2": (1600, 750, 150), "П3": (500, 500, 400)}
ASSET = re.compile(r"/stream/(?:player\.html|vendor/hls\.min\.js|hls/[-\w/]+\.(?:m3u8|ts))", re.ASCII)
TEST_STREAM = re.compile(r"/stream/testnet/P([1-3])/([a-f0-9]{32})(/hls/[-\w/]+\.(?:m3u8|ts))", re.ASCII)


class DownloadPacer:
    def __init__(self, kbps):
        self.bytes_per_second = kbps * 1000 / 8
        self.lock = threading.Lock()
        self.available_at = 0.0

    def wait(self, size):
        with self.lock:
            finish = max(time.monotonic(), self.available_at) + size / self.bytes_per_second
            self.available_at = finish
        time.sleep(max(0.0, finish - time.monotonic()))


class PlayerServer(ThreadingHTTPServer):
    def __init__(self, port):
        self.pacers = OrderedDict()
        self.pacer_lock = threading.Lock()
        handler = partial(PlayerHandler, directory=str(ROOT))
        super().__init__(("127.0.0.1", port), handler)

    def pacer(self, key, kbps):
        with self.pacer_lock:
            pacer = self.pacers.get(key)
            if pacer is None:
                pacer = self.pacers[key] = DownloadPacer(kbps)
                if len(self.pacers) > 256:
                    self.pacers.popitem(last=False)
            self.pacers.move_to_end(key)
            return pacer


class PlayerHandler(SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/stream/qoe-network":
            self.send_response(204)
            self.end_headers()
            return
        match = TEST_STREAM.fullmatch(path)
        if match:
            number, run_id, asset = match.groups()
            down, _, latency = PROFILES[f"П{number}"]
            self.pacer = self.server.pacer((number, run_id), down)
            self.path = "/stream" + asset
            time.sleep(latency / 1000)
        elif ASSET.fullmatch(path):
            self.pacer = None
            self.path = path
        else:
            self.send_error(404)
            return
        try:
            super().do_GET()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def copyfile(self, source, output):
        if self.pacer is None:
            super().copyfile(source, output)
            return
        while chunk := source.read(4096):
            self.pacer.wait(len(chunk))
            output.write(chunk)

    def do_HEAD(self):
        path = urlsplit(self.path).path
        if not ASSET.fullmatch(path):
            self.send_error(404)
            return
        self.path = path
        super().do_HEAD()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    with PlayerServer(args.port) as server:
        print(f"http://127.0.0.1:{server.server_port}/stream/player.html", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
