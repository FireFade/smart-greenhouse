"""Persist incoming MQTT messages in a bounded SQLite outbox, then forward."""

import os
import signal
import threading
import time
from contextlib import closing

import paho.mqtt.client as mqtt

from telemetry import TELEMETRY, database, readiness


class Outbox:
    def __init__(self, path, capacity):
        self.path = path
        self.capacity = capacity
        self.lock = threading.Lock()
        with closing(database(path)) as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS outbox (
                id INTEGER PRIMARY KEY, topic TEXT NOT NULL, data BLOB NOT NULL
            )""")
            self.size, = conn.execute("SELECT COUNT(*) FROM outbox").fetchone()
        self.ingress = None
        self.accepted = self.forwarded = self.dropped = 0

    def add(self, topic, data):
        with self.lock:
            if self.size >= self.capacity:
                self.dropped += 1
                return
            if self.ingress is None:
                self.ingress = database(self.path)
            with self.ingress:
                self.ingress.execute("INSERT INTO outbox(topic,data) VALUES (?,?)", (topic, data))
            self.size += 1
            self.accepted += 1

    def confirm(self, conn, ids):
        with self.lock:
            with conn:
                conn.executemany("DELETE FROM outbox WHERE id=?", ((key,) for key in ids))
            self.forwarded += len(ids)
            self.size -= len(ids)

    def info(self):
        with self.lock:
            return (f"buffer={self.size} accepted={self.accepted} "
                    f"forwarded={self.forwarded} dropped={self.dropped}")


def forward(conn, cloud, outbox, window, stopped):
    pending = {}
    last_log = 0
    while not stopped.is_set():
        confirmed = [key for key, info in pending.items() if info.is_published()]
        if confirmed:
            outbox.confirm(conn, confirmed)
            for key in confirmed:
                del pending[key]

        if cloud.is_connected() and len(pending) < window:
            rows = conn.execute("SELECT id, topic, data FROM outbox ORDER BY id LIMIT ?", (window,)).fetchall()
            for key, topic, data in rows:
                if key in pending:
                    continue
                info = cloud.publish(topic, data, qos=1)
                if info.rc != mqtt.MQTT_ERR_SUCCESS:
                    break
                pending[key] = info

        if time.monotonic() - last_log >= 1:
            print(f"{outbox.info()} pending={len(pending)} cloud={int(cloud.is_connected())}", flush=True)
            last_log = time.monotonic()
        stopped.wait(0.01)


def main():
    capacity = int(os.getenv("OUTBOX_CAPACITY", "50000"))
    window = int(os.getenv("FORWARD_WINDOW", "64"))
    if min(capacity, window) < 1:
        raise ValueError("OUTBOX_CAPACITY and FORWARD_WINDOW must be positive.")
    outbox = Outbox(os.getenv("OUTBOX_DB", "data/outbox.sqlite"), capacity)
    stopped = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stopped.set())
    edge = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="greenhouse-gateway-edge")
    cloud = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="greenhouse-gateway-cloud",
                        clean_session=False)
    cloud.max_inflight_messages_set(window)
    cloud.max_queued_messages_set(window * 2)
    cloud.reconnect_delay_set(min_delay=1, max_delay=3)

    def edge_ready(client, userdata, mid, reasons, props):
        if reasons and all(not reason.is_failure for reason in reasons):
            readiness(True)
            print("GATEWAY_READY", flush=True)

    readiness(False)
    edge.on_connect = lambda c, _, flags, reason, props: c.subscribe(
        TELEMETRY, qos=0
    ) if not reason.is_failure else None
    edge.on_subscribe = edge_ready
    edge.on_disconnect = lambda *_: readiness(False)
    edge.on_message = lambda c, u, msg: outbox.add(msg.topic, msg.payload)
    edge.connect(os.getenv("EDGE_HOST", "127.0.0.1"), int(os.getenv("EDGE_PORT", "1883")),
                 keepalive=10)
    cloud.connect_async(os.getenv("CLOUD_HOST", "127.0.0.1"), int(os.getenv("CLOUD_PORT", "1884")),
                        keepalive=10)
    cloud.loop_start()
    edge.loop_start()
    try:
        with closing(database(outbox.path)) as conn:
            forward(conn, cloud, outbox, window, stopped)
    finally:
        readiness(False)
        for client in (edge, cloud):
            client.disconnect()
            client.loop_stop()
        print(outbox.info(), flush=True)


if __name__ == "__main__":
    main()
