"""Validate MQTT telemetry and persist samples, anomalies, and rejected messages."""

import os
import time

import paho.mqtt.client as mqtt

from telemetry import TELEMETRY, database, decode, readiness

SCHEMA = """
CREATE TABLE IF NOT EXISTS readings (
    dev TEXT, boot INTEGER, seq INTEGER, ts INTEGER, rx_ms INTEGER,
    metric TEXT, unit TEXT, value REAL,
    PRIMARY KEY(dev, boot, seq)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS anomalies (
    rx_ms INTEGER, dev TEXT, boot INTEGER, seq INTEGER, kind TEXT, n INTEGER
);
CREATE INDEX IF NOT EXISTS anomalies_boot ON anomalies(boot);
CREATE TABLE IF NOT EXISTS rejected (
    rx_ms INTEGER, topic TEXT, payload BLOB, reason TEXT
);
"""


def collect(conn, message):
    now = time.time_ns() // 1_000_000
    try:
        item = decode(message.topic, message.payload)
    except (ValueError, UnicodeDecodeError, RecursionError) as error:
        with conn:
            conn.execute("INSERT INTO rejected VALUES (?, ?, ?, ?)",
                         (now, message.topic, message.payload, str(error)))
        return
    key = item["dev"], item["boot"], item["seq"]
    with conn:
        last, = conn.execute(
            "SELECT MAX(seq) FROM readings WHERE dev = ? AND boot = ?", key[:2]
        ).fetchone()
        result = conn.execute(
            "INSERT OR IGNORE INTO readings VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (*key, item["ts"], now, item["metric"], item["unit"], item["value"]),
        )
        if not result.rowcount:
            kind, count = "dup", 1
        elif key[2] < (last or 0):
            kind, count = "late", 1
        elif key[2] > (last or 0) + 1:
            kind, count = "gap", key[2] - (last or 0) - 1
        else:
            return
        conn.execute("INSERT INTO anomalies VALUES (?, ?, ?, ?, ?, ?)",
                     (now, *key, kind, count))


def main():
    db = database(os.environ.get("READINGS_DB", "data/readings.sqlite"))
    db.executescript(SCHEMA)
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="greenhouse-collector",
                         clean_session=False, manual_ack=True)

    def connect(conn, userdata, flags, reason, props):
        if not reason.is_failure:
            conn.subscribe(TELEMETRY, qos=1)

    def subscribed(conn, userdata, mid, reasons, props):
        if reasons and all(not reason.is_failure for reason in reasons):
            readiness(True)
            print(f"COLLECTOR_READY {TELEMETRY}", flush=True)

    def receive(conn, userdata, msg):
        collect(db, msg)
        if msg.qos:
            conn.ack(msg.mid, msg.qos)

    client.on_connect = connect
    client.on_subscribe = subscribed
    client.on_disconnect = lambda *_: readiness(False)
    client.on_message = receive
    readiness(False)
    client.connect(os.getenv("MQTT_HOST", "127.0.0.1"), int(os.getenv("MQTT_PORT", "1883")))
    try:
        client.loop_forever()
    except KeyboardInterrupt:
        pass
    finally:
        readiness(False)
        client.disconnect()
        db.close()


if __name__ == "__main__":
    main()
