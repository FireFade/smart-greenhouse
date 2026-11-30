"""Publish three emulated greenhouse sensor streams."""

import argparse
import heapq
import json
import math
import os
import random
import threading
import time

import paho.mqtt.client as mqtt

from telemetry import DEVICES, SITE, database


def next_boot():
    with database(os.getenv("BOOT_DB", "data/boot.sqlite")) as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS boot (id INTEGER PRIMARY KEY CHECK (id = 1), value INTEGER)")
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT value FROM boot WHERE id=1").fetchone()
        boot = max(time.time_ns() // 1_000_000, (row[0] + 1) if row else 1)
        conn.execute("INSERT OR REPLACE INTO boot VALUES (1, ?)", (boot,))
    return boot


def open_session(dev, host, port):
    state = f"{SITE}/{dev}/state"
    ready = threading.Event()
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"sensor-{dev}")
    client.will_set(state, "offline", qos=1, retain=True)

    def online(conn, userdata, flags, reason, properties):
        if not reason.is_failure:
            conn.publish(state, "online", qos=1, retain=True)
            ready.set()

    client.on_connect = online
    client.connect(host, port, keepalive=10)
    client.loop_start()
    if not ready.wait(10):
        client.loop_stop()
        raise TimeoutError(f"MQTT connection for {dev} failed")
    return client


def sample(dev, boot, seq, elapsed, rng):
    metric, unit, center, spread, _, low, high = DEVICES[dev]
    value = center + spread * math.sin(elapsed / 31 + list(DEVICES).index(dev))
    value = round(max(low, min(high, value + rng.gauss(0, spread * 0.045))), 2)
    return json.dumps(
        {"dev": dev, "boot": boot, "seq": seq, "ts": time.time_ns() // 1_000_000,
         "metric": metric, "unit": unit, "value": value},
        separators=(",", ":"),
    )


def run(args):
    rng = random.Random(args.seed)
    boot = next_boot()
    counts = dict.fromkeys(DEVICES, 0)
    clients, packets, held = {}, {}, None
    start = None

    try:
        for dev in DEVICES:
            clients[dev] = open_session(dev, args.host, args.port)
        start = time.monotonic()
        schedule = [(0.0, dev) for dev in DEVICES]
        heapq.heapify(schedule)
        print(f"SENSOR_START boot={boot} hz={args.hz or 'nominal'}", flush=True)
        while schedule:
            elapsed, dev = heapq.heappop(schedule)
            if args.duration and elapsed >= args.duration - 1e-9:
                break
            remaining = start + elapsed - time.monotonic()
            if remaining > 0:
                time.sleep(remaining)
            counts[dev] += 1
            seq = counts[dev]
            topic = f"{SITE}/{dev}/tele"
            body = sample(dev, boot, seq, elapsed, rng)
            client = clients[dev]
            if args.faults and dev == "soil-01" and seq == 3:
                held = body
            elif not (args.faults and dev == "soil-01" and seq == 4):
                packets[dev] = client.publish(topic, body, qos=0)
                if args.faults and dev == "soil-01":
                    if seq == 2:
                        packets[dev] = client.publish(topic, body, qos=0)
                    if seq == 5 and held is not None:
                        packets[dev] = client.publish(topic, held, qos=0)
                    if seq == 6:
                        packets[dev] = client.publish(topic, "{broken-json", qos=0)
            rate = args.hz or DEVICES[dev][4]
            heapq.heappush(schedule, (seq / rate, dev))
        if args.duration:
            time.sleep(max(0, start + args.duration - time.monotonic()))
    except KeyboardInterrupt:
        pass
    finally:
        if start is not None:
            runtime = time.monotonic() - start
            print("SENSOR_SUMMARY " + json.dumps(
                {"boot": boot, "seconds": round(runtime, 4), "counts": counts, "hz": args.hz},
                separators=(",", ":"),
            ), flush=True)
        for dev, client in clients.items():
            try:
                if dev in packets and packets[dev].rc == mqtt.MQTT_ERR_SUCCESS:
                    packets[dev].wait_for_publish(2)
                if client.is_connected():
                    state = client.publish(f"{SITE}/{dev}/state", "offline", qos=1, retain=True)
                    state.wait_for_publish(2)
            finally:
                client.disconnect()
                client.loop_stop()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default=os.getenv("MQTT_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("MQTT_PORT", "1883")))
    parser.add_argument("--hz", type=float, default=float(os.getenv("HZ", "0")))
    parser.add_argument("--duration", type=float, default=float(os.getenv("DURATION", "0")))
    parser.add_argument("--seed", type=int, default=73)
    parser.add_argument("--faults", action="store_true")
    args = parser.parse_args()
    if not all(math.isfinite(n) and n >= 0 for n in (args.hz, args.duration)):
        parser.error("hz and duration must be finite and nonnegative")
    run(args)


if __name__ == "__main__":
    main()
