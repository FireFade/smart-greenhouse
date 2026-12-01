"""Measure two complete Chromium playbacks for each course network profile."""

import argparse
import csv
import functools
import json
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from playwright.sync_api import sync_playwright

if __package__:
    from .serve_player import PROFILES
else:
    from serve_player import PROFILES

ROOT = Path(__file__).resolve().parents[1]
FIELDS = ["profile", "startup_s", "switches", "stalls", "stall_s", "avg_kbps"]


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, message, *args):
        pass


def measure(browser, url, name):
    down, up, latency = PROFILES[name]
    context = browser.new_context()
    try:
        page = context.new_page()
        page.goto(url)
        page.wait_for_function("window.Hls?.isSupported()")
        session = context.new_cdp_session(page)
        session.send("Network.enable")
        session.send("Network.setCacheDisabled", {"cacheDisabled": True})
        session.send("Network.emulateNetworkConditions", {
            "offline": False, "latency": latency,
            "downloadThroughput": down * 1000 / 8,
            "uploadThroughput": up * 1000 / 8,
        })
        page.locator("#profile").select_option(value=f"P{name[-1]}")
        page.locator("#start").click()
        page.wait_for_function(
            "window.lastQoe || window.qoeError",
            timeout=240_000,
        )
        row = page.evaluate("window.lastQoe")
        if not row or not row["levels_s"] or abs(row["video_s"] - 60) > 0.2:
            raise RuntimeError(f"{name}: invalid playback. {page.evaluate('window.qoeError') or page.locator('#status').inner_text()}")
        return row
    finally:
        context.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", default="chrome")
    parser.add_argument("--output", type=Path, default=ROOT / "results" / "qoe.csv")
    parser.add_argument("--repeats", type=int, default=2, choices=range(1, 9))
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    handler = functools.partial(QuietHandler, directory=str(ROOT))
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        server.daemon_threads = True
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/stream/player.html?mode=devtools"
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(channel=args.channel, headless=True)
                details = args.output.with_suffix(".runs.jsonl")
                with args.output.open("w", encoding="utf-8", newline="") as output, details.open(
                    "w", encoding="utf-8"
                ) as logs:
                    writer = csv.DictWriter(output, fieldnames=FIELDS, extrasaction="ignore")
                    writer.writeheader()
                    for name in PROFILES:
                        for repeat in range(1, args.repeats + 1):
                            print(f"{name} · run {repeat}", flush=True)
                            row = measure(browser, url, name)
                            print(row, flush=True)
                            writer.writerow(row)
                            logs.write(json.dumps({"run": repeat, **row}, ensure_ascii=False) + "\n")
                            output.flush()
                            logs.flush()
                browser.close()
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    main()
