"""Live ESP32 data over MQTT.

This is the real-hardware counterpart to sim.py. An ESP32 (or any device)
publishes a JSON reading to a public MQTT broker on the topic

    tirtha/nodes/<NODE_ID>/readings

(the exact broker and topic prefix TIRTHA already carries in
``store.mqtt_broker`` / ``store.mqtt_topic_prefix`` — this module is what
actually listens on them). No account or server is needed: the public
HiveMQ broker (broker.hivemq.com:1883) accepts anonymous publish/subscribe,
which is why that's the default.

The client here is a minimal, dependency-free MQTT 3.1.1 subscriber
(QoS 0 only) built on raw sockets, so no extra wheel has to be bundled into
the compiled app. It runs in a background thread and hands received
readings to the UI thread through a small thread-safe queue; ``live_tick()``
drains that queue on the existing 4-second poll loop, the same way
``step_demo_tick()`` does for the simulator.

Expected JSON payload (extra fields are ignored):
    {"node_id": "TIRTHA_N002", "ph": 7.1, "turbidity": 0.9,
     "temperature": 25.4, "flow_rate": 18.2, "device_status": "online"}

If "node_id" is left out of the payload, it is taken from the topic itself
(the segment between "nodes/" and "/readings"), so the ESP sketch can just
publish to its own topic without repeating the id in the body.

A node that has not published anything for LIVE_TIMEOUT_S seconds is marked
offline automatically (heartbeat loss), unless a person has manually taken
it offline from the admin Nodes tab, in which case it is left alone.
"""

from __future__ import annotations

import json
import socket
import ssl as ssl_module
import struct
import threading
import time
from datetime import datetime
from queue import Empty, Queue
from typing import Optional

LIVE_TIMEOUT_S = 90.0          # no message in this long -> mark offline
RECONNECT_DELAY_S = 5.0
KEEPALIVE_S = 45
SOCKET_TIMEOUT_S = 15.0


# ---------------------------------------------------------------------------
# a minimal MQTT 3.1.1 client: CONNECT, SUBSCRIBE, PUBLISH(in), PINGREQ only
# ---------------------------------------------------------------------------
def _encode_len(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n % 128
        n //= 128
        if n > 0:
            b |= 0x80
        out.append(b)
        if n == 0:
            return bytes(out)


def _encode_str(s: str) -> bytes:
    b = s.encode("utf-8")
    return struct.pack("!H", len(b)) + b


def _read_exact(sock, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("MQTT socket closed")
        buf += chunk
    return bytes(buf)


def _read_remaining_len(sock) -> int:
    mult, value = 1, 0
    while True:
        b = _read_exact(sock, 1)[0]
        value += (b & 0x7F) * mult
        if not (b & 0x80):
            return value
        mult *= 128


class MiniMQTTClient:
    """Subscribe-only MQTT client, QoS 0, no TLS by default."""

    def __init__(self, host: str, port: int, topic_filter: str, on_message, client_id: str,
                 use_tls: bool = False):
        self.host, self.port, self.topic_filter = host, port, topic_filter
        self.on_message = on_message
        self.client_id = client_id
        self.use_tls = use_tls
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.connected = False
        self.last_error = ""

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.connected = False

    def _connect_socket(self):
        sock = socket.create_connection((self.host, self.port), timeout=SOCKET_TIMEOUT_S)
        if self.use_tls:
            ctx = ssl_module.create_default_context()
            sock = ctx.wrap_socket(sock, server_hostname=self.host)
        sock.settimeout(SOCKET_TIMEOUT_S)
        return sock

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self._session()
            except Exception as exc:  # noqa: BLE001 - keep the listener alive
                self.last_error = str(exc)
                self.connected = False
            if self._stop.is_set():
                return
            time.sleep(RECONNECT_DELAY_S)

    def _session(self) -> None:
        sock = self._connect_socket()
        try:
            # CONNECT: protocol name "MQTT", level 4, clean session, keepalive
            payload = _encode_str("MQTT") + bytes([0x04, 0x02]) + struct.pack("!H", KEEPALIVE_S)
            payload += _encode_str(self.client_id)
            sock.sendall(bytes([0x10]) + _encode_len(len(payload)) + payload)
            hdr = _read_exact(sock, 1)[0]
            rl = _read_remaining_len(sock)
            body = _read_exact(sock, rl)
            if hdr != 0x20 or len(body) < 2 or body[1] != 0x00:
                raise ConnectionError(f"MQTT CONNECT refused (code {body[1] if len(body) > 1 else '?'})")

            # SUBSCRIBE
            sub = struct.pack("!H", 1) + _encode_str(self.topic_filter) + bytes([0x00])
            sock.sendall(bytes([0x82]) + _encode_len(len(sub)) + sub)

            self.connected = True
            last_ping = time.time()
            while not self._stop.is_set():
                sock.settimeout(5.0)
                try:
                    hdr_b = sock.recv(1)
                except socket.timeout:
                    hdr_b = b""
                now = time.time()
                if now - last_ping > KEEPALIVE_S * 0.6:
                    sock.sendall(b"\xc0\x00")
                    last_ping = now
                if not hdr_b:
                    continue
                hdr = hdr_b[0]
                ptype = hdr >> 4
                rl = _read_remaining_len(sock)
                body = _read_exact(sock, rl) if rl else b""
                if ptype == 3:  # PUBLISH
                    tlen = struct.unpack("!H", body[:2])[0]
                    topic = body[2:2 + tlen].decode("utf-8", "ignore")
                    qos = (hdr >> 1) & 0x03
                    offset = 2 + tlen + (2 if qos else 0)
                    msg = body[offset:]
                    try:
                        self.on_message(topic, msg)
                    except Exception:  # noqa: BLE001
                        pass
                # CONNACK(2)/SUBACK(9)/PINGRESP(13) need no reply at QoS0
        finally:
            self.connected = False
            try:
                sock.close()
            except Exception:  # noqa: BLE001
                pass


# ---------------------------------------------------------------------------
# wiring into TirthaStore
# ---------------------------------------------------------------------------
def install(store_cls, SensorReading, NotificationRecord) -> None:
    from tirtha_core import evaluate_node_status

    def live(self):
        inst = getattr(self, "_live", None)
        if inst is None:
            inst = {"client": None, "queue": Queue(), "last_seen": {}, "client_id":
                     f"tirtha-app-{int(time.time()) % 100000}"}
            self._live = inst
        return inst

    def _on_mqtt_message(self, topic: str, payload: bytes) -> None:
        inst = live(self)
        try:
            data = json.loads(payload.decode("utf-8"))
        except Exception:  # noqa: BLE001
            return
        node_id = data.get("node_id")
        if not node_id:
            parts = topic.split("/")
            node_id = parts[2] if len(parts) >= 3 else None
        if not node_id:
            return
        inst["queue"].put((node_id, data, time.time()))

    def enable_live_mode(self, broker: Optional[str] = None, use_tls: bool = False) -> None:
        inst = live(self)
        if broker:
            self.mqtt_broker = broker
        host, _, port_s = self.mqtt_broker.partition(":")
        port = int(port_s) if port_s.isdigit() else (8883 if use_tls else 1883)
        topic_filter = self.mqtt_topic_prefix.format(node_id="+")
        if inst["client"] is not None:
            inst["client"].stop()
        client = MiniMQTTClient(host, port, topic_filter,
                                 lambda t, m: _on_mqtt_message(self, t, m),
                                 inst["client_id"], use_tls=use_tls)
        client.start()
        inst["client"] = client
        self.live_mode = True
        self.demo_mode = False
        self._sim_manual = set()

    def disable_live_mode(self) -> None:
        inst = live(self)
        if inst["client"] is not None:
            inst["client"].stop()
        self.live_mode = False

    def _rebuild_live_notifications(self, now) -> None:
        bad = [n for n in self.nodes.values()
               if n.connected and evaluate_node_status(n, self.thresholds) != "Normal"]
        notes = []
        if bad:
            names = ", ".join(n.name for n in bad[:3])
            notes.append(NotificationRecord("NOTIF-LIVE-1", "all", None, None,
                                            "Unusual live readings",
                                            f"Live sensors flagged: {names}. Engineers have been alerted.",
                                            "warning", now))
        else:
            notes.append(NotificationRecord("NOTIF-LIVE-1", "all", None, None,
                                            "Network operating normally",
                                            "Live ESP readings are within limits.", "info", now))
        kept = [n for n in self.notifications if not str(n.notif_id).startswith("NOTIF-LIVE")]
        self.notifications = notes + kept

    def live_tick(self) -> None:
        if not getattr(self, "live_mode", False):
            return
        inst = live(self)
        now = datetime.now()
        touched = False
        while True:
            try:
                node_id, data, recv_t = inst["queue"].get_nowait()
            except Empty:
                break
            node = self.nodes.get(node_id)
            if node is None or node_id in getattr(self, "_sim_manual", set()):
                continue
            try:
                reading = SensorReading(
                    node_id=node_id, timestamp=now,
                    ph=float(data.get("ph", node.reading_or_zero().ph)),
                    turbidity=float(data.get("turbidity", node.reading_or_zero().turbidity)),
                    temperature=float(data.get("temperature", node.reading_or_zero().temperature)),
                    flow_rate=float(data.get("flow_rate", node.reading_or_zero().flow_rate)),
                    device_status=str(data.get("device_status", "online")))
            except (TypeError, ValueError):
                continue
            node.connected = True
            node.sensor_health = "Healthy (Live ESP)"
            node.current_reading = reading
            node.last_seen = now
            node.history.append(reading)
            if len(node.history) > 48:
                node.history = node.history[-48:]
            inst["last_seen"][node_id] = recv_t
            touched = True
        # heartbeat loss -> offline
        for nid, node in self.nodes.items():
            if nid in getattr(self, "_sim_manual", set()):
                continue
            seen = inst["last_seen"].get(nid)
            if seen is not None and node.connected and (time.time() - seen) > LIVE_TIMEOUT_S:
                node.connected = False
                node.current_reading = None
                node.sensor_health = "No heartbeat (live ESP)"
                touched = True
        if touched:
            self._refresh_alerts_and_incidents()
            _rebuild_live_notifications(self, now)

    def live_status(self) -> dict:
        inst = live(self)
        client = inst["client"]
        reporting = [nid for nid, node in self.nodes.items() if node.connected
                     and node.sensor_health == "Healthy (Live ESP)"]
        age = None
        if inst["last_seen"]:
            age = time.time() - max(inst["last_seen"].values())
        return {"broker": self.mqtt_broker, "topic": self.mqtt_topic_prefix,
                "socket_connected": bool(client and client.connected),
                "last_error": client.last_error if client else "",
                "nodes_reporting": reporting, "last_message_age_s": age}

    store_cls.live_mode = False
    store_cls.enable_live_mode = enable_live_mode
    store_cls.disable_live_mode = disable_live_mode
    store_cls.live_tick = live_tick
    store_cls.live_status = live_status
