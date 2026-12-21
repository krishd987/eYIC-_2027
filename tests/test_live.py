import json
import struct
import sys
import threading
import time

sys.path.insert(0, "/home/claude/src")
sys.path.insert(0, "/home/claude")

import test_mqtt_broker as broker
import live

PORT = 18831
ready = threading.Event()
threading.Thread(target=broker.serve, args=(PORT, ready), daemon=True).start()
ready.wait()


def _encode_str(s):
    b = s.encode()
    return struct.pack("!H", len(b)) + b


def publish(topic, payload):
    import socket
    s = socket.create_connection(("127.0.0.1", PORT), timeout=3)
    conn_payload = _encode_str("MQTT") + bytes([0x04, 0x02]) + struct.pack("!H", 30) + _encode_str("pub")
    s.sendall(bytes([0x10]) + live._encode_len(len(conn_payload)) + conn_payload)
    s.recv(4)  # CONNACK
    body = _encode_str(topic) + json.dumps(payload).encode()
    s.sendall(bytes([0x30]) + live._encode_len(len(body)) + body)
    time.sleep(0.3)
    s.close()


received = []
client = live.MiniMQTTClient("127.0.0.1", PORT, "tirtha/nodes/+/readings",
                             lambda t, m: received.append((t, json.loads(m))), "sub-test")
client.start()
time.sleep(0.5)
assert client.connected, "client failed to connect to test broker"
publish("tirtha/nodes/TIRTHA_N002/readings",
        {"node_id": "TIRTHA_N002", "ph": 7.4, "turbidity": 1.2, "temperature": 25.1,
         "flow_rate": 18.0, "device_status": "online"})
time.sleep(0.5)
assert len(received) == 1, f"expected 1 message, got {received}"
topic, data = received[0]
assert topic == "tirtha/nodes/TIRTHA_N002/readings"
assert data["ph"] == 7.4
print("MQTT client round-trip OK:", received)

# no-node-id-in-payload path (topic-derived id)
publish("tirtha/nodes/TIRTHA_N003/readings",
        {"ph": 6.9, "turbidity": 0.8, "temperature": 24.5, "flow_rate": 15.0})
time.sleep(0.4)
assert len(received) == 2
print("Topic-derived node id OK:", received[1])
client.stop()
print("ALL PASS")
