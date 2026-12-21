import sys, json, time
sys.path.insert(0, "/home/claude/alerts")
import sms_watcher as W

cfg = json.loads(open("/home/claude/alerts/config.example.json").read())
cfg["recipients"] = ["9199XXXXXXX"]
sent = []
W.send_sms = lambda cfg, msg: sent.append(msg)  # stub out real network call

# 1. good reading -> no problems, no sms
W._last_alert.clear()
good = {"node_id": "TIRTHA_N002", "ph": 7.1, "turbidity": 0.9, "temperature": 25.0,
        "flow_rate": 18.0, "device_status": "online"}
assert W.evaluate(good, cfg["thresholds"]) == []
W.handle_reading(cfg, "tirtha/nodes/TIRTHA_N002/readings", json.dumps(good).encode())
assert sent == [], f"should not have texted for a good reading: {sent}"

# 2. bad reading -> texts once
bad = {"node_id": "TIRTHA_N002", "ph": 5.9, "turbidity": 9.0, "temperature": 25.0,
       "flow_rate": 18.0, "device_status": "online"}
problems = W.evaluate(bad, cfg["thresholds"])
print("problems:", problems)
assert len(problems) == 2, problems
W.handle_reading(cfg, "tirtha/nodes/TIRTHA_N002/readings", json.dumps(bad).encode())
assert len(sent) == 1, sent
print("first SMS:", sent[0])

# 3. same bad reading again immediately -> cooldown, no second text
W.handle_reading(cfg, "tirtha/nodes/TIRTHA_N002/readings", json.dumps(bad).encode())
assert len(sent) == 1, f"cooldown should have suppressed a second text: {sent}"

# 4. force cooldown to have expired -> texts again
key = "TIRTHA_N002:" + "|".join(problems)
W._last_alert[key] = time.time() - 16 * 60
W.handle_reading(cfg, "tirtha/nodes/TIRTHA_N002/readings", json.dumps(bad).encode())
assert len(sent) == 2, sent

# 5. offline device -> single "device reports" problem regardless of other fields
offline = {"node_id": "TIRTHA_N003", "ph": 7.0, "turbidity": 0.5, "temperature": 25.0,
          "flow_rate": 18.0, "device_status": "offline"}
probs = W.evaluate(offline, cfg["thresholds"])
assert probs == ["device reports 'offline'"], probs

# 6. node_id derived from topic when payload omits it
no_id = {"ph": 9.2, "turbidity": 0.5, "temperature": 25.0, "flow_rate": 18.0, "device_status": "online"}
W._last_alert.clear()
sent.clear()
W.handle_reading(cfg, "tirtha/nodes/TIRTHA_N009/readings", json.dumps(no_id).encode())
assert len(sent) == 1 and "TIRTHA_N009" in sent[0], sent

print("ALL SMS-WATCHER CHECKS PASS")
