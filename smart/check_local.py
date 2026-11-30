"""Run the telemetry fault, link-loss and load checks with two local Mosquitto processes."""

import argparse
import csv
import json
import os
import re
import select
import socket
import socketserver
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import ExitStack
from pathlib import Path

from stats import COLUMNS, summarize

ROOT = Path(__file__).resolve().parents[1]
SMART = ROOT / "smart"
STAGES = (10, 100, 200, 250, 300, 350, 400, 450, 500)
STATUS = re.compile(r"buffer=(\d+) accepted=(\d+) forwarded=(\d+) dropped=(\d+) pending=(\d+) cloud=(\d+)")


class Link(socketserver.ThreadingTCPServer):
    """A controllable TCP link only on the gateway-to-cloud route."""

    daemon_threads = True

    def __init__(self, target):
        super().__init__(("127.0.0.1", 0), Relay)
        self.target = target
        self.lock = threading.Lock()
        self.links = set()
        self.enabled = True

    def enable(self, enabled):
        with self.lock:
            self.enabled = enabled
            if not enabled:
                for connection in self.links:
                    try:
                        connection.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass


class Relay(socketserver.BaseRequestHandler):
    def handle(self):
        server = self.server
        with server.lock:
            if not server.enabled:
                return
            upstream = socket.create_connection(("127.0.0.1", server.target), timeout=3)
            upstream.settimeout(None)
            server.links.update((upstream, self.request))
        try:
            peers = {self.request: upstream, upstream: self.request}
            while True:
                ready, _, _ = select.select(peers, [], [], 1)
                for current in ready:
                    packet = current.recv(65536)
                    if not packet:
                        return
                    peers[current].sendall(packet)
        except OSError:
            return
        finally:
            with server.lock:
                server.links.difference_update((upstream, self.request))
            upstream.close()


def free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def port_open(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def wait_for(condition, seconds=12, label="condition"):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if result := condition():
            return result
        time.sleep(0.05)
    raise TimeoutError(label)


def stop_process(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def launch(stack, cmd, logfile, env=None):
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    output = stack.enter_context(logfile.open("wb"))
    process = subprocess.Popen(
        cmd, cwd=ROOT, stdout=output, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
        env={**os.environ, "PYTHONUNBUFFERED": "1", **(env or {})}, creationflags=flags,
    )
    stack.callback(stop_process, process)
    return process


def logtext(path):
    return path.read_text(encoding="utf-8", errors="replace")


def summary(path):
    line = next(line for line in logtext(path).splitlines() if line.startswith("SENSOR_SUMMARY "))
    return json.loads(line.split(" ", 1)[1])


def sensor(stack, folder, stage, edge, hz, seconds, faults=False):
    path = folder / f"sensor-{stage}.log"
    cmd = [sys.executable, str(SMART / "sensors.py"), "--port", str(edge),
           "--hz", str(hz), "--duration", str(seconds)]
    if faults:
        cmd.append("--faults")
    proc = launch(stack, cmd, path, {"BOOT_DB": str(folder / "boots.sqlite")})
    wait_for(lambda: "SENSOR_START" in logtext(path) or proc.poll() is not None,
             label=f"sensor startup: {path}")
    if proc.poll() is not None and proc.returncode:
        raise RuntimeError(logtext(path))
    return proc, path


def end_sensor(proc, path, limit):
    if proc.wait(timeout=limit):
        raise RuntimeError(logtext(path))
    return summary(path)


def broker(stack, executable, folder, name):
    port = free_port()
    config = folder / f"{name}.conf"
    config.write_text(
        f"listener {port} 127.0.0.1\nallow_anonymous true\n"
        "set_tcp_nodelay true\nmax_queued_messages 50000\n"
        "max_packet_size 16384\npersistence false\n",
        encoding="ascii",
    )
    log = folder / f"{name}.log"
    proc = launch(stack, [str(executable), "-c", str(config)], log)
    wait_for(lambda: port_open(port) or proc.poll() is not None, label=f"{name} port")
    if proc.poll() is not None:
        raise RuntimeError(logtext(log))
    return port


def collector(stack, port, folder, name):
    logfile = folder / f"{name}.log"
    db = folder / f"{name}.sqlite"
    proc = launch(stack, [sys.executable, str(SMART / "collector.py")], logfile,
                  {"MQTT_PORT": str(port), "READINGS_DB": str(db)})
    wait_for(lambda: "COLLECTOR_READY" in logtext(logfile) or proc.poll() is not None,
             label=f"{name} subscription")
    if proc.poll() is not None:
        raise RuntimeError(logtext(logfile))
    return proc, db


def status(log):
    matches = list(STATUS.finditer(logtext(log)))
    return tuple(map(int, matches[-1].groups())) if matches else None


def drain(log):
    time.sleep(1.2)

    def empty():
        record = status(log)
        return record if record and record[0] == record[4] == 0 and record[5] == 1 else None

    return wait_for(empty, seconds=90, label=f"outbox drain: {log}")


def results(db, plan):
    with sqlite3.connect(db) as connection:
        return list(summarize(connection, {item["boot"]: item for item in plan}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mosquitto", required=True, type=Path)
    parser.add_argument("--step-seconds", type=int, default=12)
    parser.add_argument("--outage-seconds", type=int, default=60)
    parser.add_argument("--only-load", action="store_true")
    parser.add_argument("--rates-hz", type=int, nargs="+", default=STAGES,
                        help="per-sensor rates for the load steps, in Hz")
    args = parser.parse_args()
    if min(args.step_seconds, args.outage_seconds, *args.rates_hz) < 1:
        parser.error("experiment durations and rates must be positive")
    executable = args.mosquitto.resolve(strict=True)
    folder = ROOT / "data" / time.strftime("local-%Y%m%d-%H%M%S")
    folder.mkdir(parents=True)
    print(folder, flush=True)

    checks = {}
    with ExitStack() as stack:
        edge = broker(stack, executable, folder, "edge")
        cloud = broker(stack, executable, folder, "cloud")
        if not args.only_load:
            check, direct_db = collector(stack, edge, folder, "collector-direct")
            proc, path = sensor(stack, folder, "faults", edge, 3, 4, faults=True)
            direct_plan = end_sensor(proc, path, 10)
            time.sleep(0.8)
            direct = results(direct_db, [direct_plan])[0]
            with sqlite3.connect(direct_db) as conn:
                events = conn.execute("SELECT kind, COUNT(*), SUM(n) FROM anomalies GROUP BY kind").fetchall()
                rejected, = conn.execute("SELECT COUNT(*) FROM rejected").fetchone()
            if direct[2] != 36 or direct[3] != 35 or direct[5:7] != [1, 1] or rejected != 1:
                raise RuntimeError(f"Unexpected fault experiment outcome: {direct}, rejected={rejected}")
            print(f"Fault test: {direct}, {events}, rejected={rejected}", flush=True)
            stop_process(check)

        cloud_port = cloud
        if not args.only_load:
            link = stack.enter_context(Link(cloud))
            relay = threading.Thread(target=link.serve_forever, daemon=True)
            relay.start()
            stack.callback(relay.join)
            stack.callback(link.shutdown)
            cloud_port = link.server_address[1]
        _, cloud_db = collector(stack, cloud, folder, "collector-cloud")
        gateway_log = folder / "gateway.log"
        gw = launch(stack, [sys.executable, str(SMART / "gateway.py")], gateway_log, {
            "EDGE_PORT": str(edge), "CLOUD_PORT": str(cloud_port),
            "OUTBOX_DB": str(folder / "outbox.sqlite"), "OUTBOX_CAPACITY": "10000",
        })
        wait_for(lambda: "GATEWAY_READY" in logtext(gateway_log) or gw.poll() is not None,
                 label="gateway subscription")
        wait_for(lambda: (status(gateway_log) or [0])[-1] == 1, label="gateway cloud connection")
        if gw.poll() is not None:
            raise RuntimeError(logtext(gateway_log))

        if not args.only_load:
            proc, path = sensor(stack, folder, "outage", edge, 10, args.outage_seconds + 12)
            time.sleep(2)
            cut = time.monotonic()
            link.enable(False)
            time.sleep(args.outage_seconds)
            offline = status(gateway_log)
            link.enable(True)
            outage_elapsed = time.monotonic() - cut
            regained = wait_for(lambda: (
                s if (s := status(gateway_log)) and s[0] == s[4] == 0 and s[5] == 1 else None
            ), seconds=90, label="drain after link recovery")
            recovery = time.monotonic() - cut - outage_elapsed
            outage_plan = end_sensor(proc, path, 15)
            final = drain(gateway_log)
            time.sleep(0.5)
            outage = next(row for row in results(cloud_db, [outage_plan]) if row[0] == outage_plan["boot"])
            if outage[2] != outage[3] or final[3] != 0:
                raise RuntimeError(f"Outage unexpectedly lost readings: {outage}, gateway {final}")
            print(f"Outage: {outage}, offline={offline}, regained={regained}, recovery={recovery:.2f}s", flush=True)

            checks = {
                "direct": direct, "anomalies": events, "rejected": rejected,
                "outage": outage, "offline_status": offline, "final_status": final,
                "outage_seconds": outage_elapsed, "recovery_seconds": recovery,
            }

        load = []
        stages = []
        for hz in args.rates_hz:
            start = status(gateway_log)
            mark = len(logtext(gateway_log))
            proc, path = sensor(stack, folder, f"load-{hz}", edge, hz, args.step_seconds)
            load.append(end_sensor(proc, path, args.step_seconds + 15))
            end = drain(gateway_log)
            max_queue = max(
                (int(m[1]) for m in STATUS.finditer(logtext(gateway_log)[mark:])), default=0,
            )
            stages.append({"hz": hz, "buffer_max_sampled": max_queue,
                           "gateway_accepted": end[1] - start[1],
                           "gateway_forwarded": end[2] - start[2], "gateway_dropped": end[3] - start[3]})
            print(f"Load stage {hz} Hz: {stages[-1]}", flush=True)

        boots = {item["boot"] for item in load}
        measured = [r for r in results(cloud_db, load) if r[0] in boots]
        details = {"stage_seconds": args.step_seconds, "stages": stages, **checks}
        (folder / "report.json").write_text(json.dumps(details, indent=2), encoding="utf-8")

    output = ROOT / "results" / "load.csv"
    output.parent.mkdir(exist_ok=True)
    with output.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(COLUMNS)
        writer.writerows(measured)
    subprocess.run([
        sys.executable, str(SMART / "plot.py"), "--title", "Локальний експеримент · Mosquitto 2",
    ], check=True, cwd=ROOT)
    print(output, flush=True)


if __name__ == "__main__":
    main()
