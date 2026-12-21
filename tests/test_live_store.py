import sys, time, json, threading
sys.path.insert(0, "/home/claude/test")
sys.path.insert(0, "/home/claude/src")
sys.path.insert(0, "/home/claude")

import tirtha_core as tc
import sim
import live
import test_mqtt_broker as broker

sim.install(tc.TirthaStore, tc.SensorReading, tc.NotificationRecord)
live.install(tc.TirthaStore, tc.SensorReading, tc.NotificationRecord)

store = tc.TirthaStore()
print("nodes:", list(store.nodes.keys()))
print("mqtt_broker:", store.mqtt_broker, "topic:", store.mqtt_topic_prefix)

PORT = 18840
ready = threading.Event()
threading.Thread(target=broker.serve, args=(PORT, ready), daemon=True).start()
ready.wait()

store.enable_live_mode(broker=f"127.0.0.1:{PORT}")
time.sleep(0.6)
st = store.live_status()
print("live_status after connect:", st)
assert st["socket_connected"], "client did not connect"

import struct
def _encode_str(s):
    b = s.encode()
    return struct.pack("!H", len(b)) + b

def publish(topic, payload):
    import socket
    s = socket.create_connection(("127.0.0.1", PORT), timeout=3)
    conn_payload = _encode_str("MQTT") + bytes([0x04, 0x02]) + struct.pack("!H", 30) + _encode_str("pub")
    s.sendall(bytes([0x10]) + live._encode_len(len(conn_payload)) + conn_payload)
    s.recv(4)
    body = _encode_str(topic) + json.dumps(payload).encode()
    s.sendall(bytes([0x30]) + live._encode_len(len(body)) + body)
    time.sleep(0.3)
    s.close()

# publish a bad (critical) reading for N002
publish("tirtha/nodes/TIRTHA_N002/readings",
        {"ph": 5.8, "turbidity": 9.0, "temperature": 26.0, "flow_rate": 10.0, "device_status": "online"})
time.sleep(0.3)
store.live_tick()
n2 = store.nodes["TIRTHA_N002"]
print("N002 connected:", n2.connected, "ph:", n2.current_reading.ph, "health:", n2.sensor_health)
assert n2.connected and n2.current_reading.ph == 5.8
print("alerts after bad reading:", [ (a.parameter, a.severity) for a in store.alerts ])
print("notifications:", [ (n.notif_id, n.title) for n in store.notifications[:3] ])
assert any(nid.startswith("NOTIF-LIVE") for nid, _ in [(n.notif_id, n.title) for n in store.notifications])

# a good reading for N003
publish("tirtha/nodes/TIRTHA_N003/readings",
        {"ph": 7.2, "turbidity": 0.8, "temperature": 25.0, "flow_rate": 18.0, "device_status": "online"})
time.sleep(0.3)
store.live_tick()
n3 = store.nodes["TIRTHA_N003"]
assert n3.connected and n3.current_reading.ph == 7.2
print("N003 OK:", n3.current_reading)

store.disable_live_mode()
print("ALL STORE-LEVEL CHECKS PASS")
