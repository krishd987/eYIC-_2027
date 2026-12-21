#!/usr/bin/env python3
"""TIRTHA SMS alert watcher.

Runs on any PC/laptop/Raspberry Pi with internet access (not on the phone,
and not on the ESP32 - sending real SMS needs a telecom API, which needs an
account only a person can set up). It subscribes to the same public MQTT
broker the ESP32 publishes to and the TIRTHA app listens on, and texts you
when a reading is "not ideal" - i.e. outside the same thresholds the app
itself uses to call a reading Warning/Critical (see ThresholdConfig in
tirtha_core.py): pH outside 6.5-8.5, turbidity above 5.0 NTU, temperature
outside 10-35 C, flow below 2.0 L/min when the node should be active, or the
device reporting anything other than "online".

Setup:
    pip install paho-mqtt requests
    cp config.example.json config.json
    # edit config.json: your phone number(s) and one provider's API key
    python3 sms_watcher.py

Providers (pick one in config.json -> "sms_provider"):
    "fast2sms" - fast2sms.com, Indian numbers, has a free quota, no Twilio-style
                 phone number needed. Get an API key from fast2sms.com (Dev API).
    "twilio"   - twilio.com, works worldwide, needs a Twilio phone number
                 (free trial credit available). Get account_sid/auth_token/
                 from_number from the Twilio console.

A cooldown (config "cooldown_minutes", default 15) stops the same problem on
the same node from texting you again and again while it's still ongoing -
you get one SMS when it starts, and another only once it's been resolved and
breaks again, or the cooldown has elapsed.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

try:
    import paho.mqtt.client as mqtt
except ImportError:
    sys.exit("Missing dependency. Run: pip install paho-mqtt requests")

try:
    import requests
except ImportError:
    sys.exit("Missing dependency. Run: pip install paho-mqtt requests")

HERE = Path(__file__).resolve().parent
LOG_PATH = HERE / "alerts_log.csv"

_last_alert: Dict[str, float] = {}  # f"{node_id}:{problem}" -> last-sent unix time


# ---------------------------------------------------------------------------
def load_config(path: Path) -> dict:
    if not path.exists():
        sys.exit(f"Config file not found: {path}\n"
                 f"Copy config.example.json to {path.name} and fill in your details first.")
    return json.loads(path.read_text())


def evaluate(reading: dict, t: dict) -> List[str]:
    """Return a list of human-readable problems, or [] if the reading is fine."""
    problems = []
    if reading.get("device_status", "online") != "online":
        problems.append(f"device reports '{reading.get('device_status')}'")
        return problems  # other fields are meaningless if the device itself is unwell
    ph = reading.get("ph")
    if ph is not None and not (t["ph_min"] <= ph <= t["ph_max"]):
        problems.append(f"pH {ph:.2f} outside {t['ph_min']}-{t['ph_max']}")
    turb = reading.get("turbidity")
    if turb is not None and turb > t["turbidity_warn_max"]:
        problems.append(f"turbidity {turb:.2f} NTU above {t['turbidity_warn_max']}")
    temp = reading.get("temperature")
    if temp is not None and not (t["temp_min"] <= temp <= t["temp_max"]):
        problems.append(f"temperature {temp:.1f}C outside {t['temp_min']}-{t['temp_max']}")
    flow = reading.get("flow_rate")
    if flow is not None and flow < t["flow_min_active"]:
        problems.append(f"flow {flow:.1f} L/min below {t['flow_min_active']}")
    return problems


# ---------------------------------------------------------------------------
def send_fast2sms(cfg: dict, message: str) -> None:
    resp = requests.post("https://www.fast2sms.com/dev/bulkV2",
                         headers={"authorization": cfg["fast2sms"]["api_key"]},
                         data={"route": "q", "message": message,
                               "language": "english", "flash": 0,
                               "numbers": ",".join(cfg["recipients"])},
                         timeout=15)
    resp.raise_for_status()
    body = resp.json()
    if not body.get("return"):
        raise RuntimeError(f"Fast2SMS refused: {body}")


def send_twilio(cfg: dict, message: str) -> None:
    tw = cfg["twilio"]
    url = f"https://api.twilio.com/2010-04-01/Accounts/{tw['account_sid']}/Messages.json"
    for number in cfg["recipients"]:
        resp = requests.post(url, auth=(tw["account_sid"], tw["auth_token"]),
                             data={"From": tw["from_number"], "To": number, "Body": message},
                             timeout=15)
        if resp.status_code >= 300:
            raise RuntimeError(f"Twilio refused ({resp.status_code}): {resp.text[:200]}")


def send_sms(cfg: dict, message: str) -> None:
    provider = cfg.get("sms_provider", "fast2sms")
    if provider == "fast2sms":
        send_fast2sms(cfg, message)
    elif provider == "twilio":
        send_twilio(cfg, message)
    else:
        raise ValueError(f"Unknown sms_provider: {provider}")


# ---------------------------------------------------------------------------
def log_row(node_id: str, problems: List[str], texted: bool) -> None:
    is_new = not LOG_PATH.exists()
    with LOG_PATH.open("a", newline="") as f:
        w = csv.writer(f)
        if is_new:
            w.writerow(["timestamp", "node_id", "problems", "sms_sent"])
        w.writerow([datetime.now().isoformat(timespec="seconds"), node_id,
                    "; ".join(problems), "yes" if texted else "no (cooldown)"])


def handle_reading(cfg: dict, topic: str, payload: bytes) -> None:
    try:
        data = json.loads(payload.decode("utf-8"))
    except Exception:
        print(f"[warn] could not parse payload on {topic}: {payload[:120]!r}")
        return
    node_id = data.get("node_id") or (topic.split("/")[2] if topic.count("/") >= 2 else topic)
    problems = evaluate(data, cfg["thresholds"])
    if not problems:
        return
    key = f"{node_id}:{'|'.join(problems)}"
    now = time.time()
    cooldown_s = cfg.get("cooldown_minutes", 15) * 60
    last = _last_alert.get(key)
    texted = False
    if last is None or (now - last) > cooldown_s:
        message = (f"TIRTHA alert: {node_id} - {', '.join(problems)}. "
                   f"({datetime.now().strftime('%H:%M')})")
        try:
            send_sms(cfg, message)
            texted = True
            _last_alert[key] = now
            print(f"[sms sent] {message}")
        except Exception as exc:
            print(f"[error] could not send SMS: {exc}")
    else:
        remaining = int(cooldown_s - (now - last))
        print(f"[cooldown] {node_id}: {', '.join(problems)} (next SMS possible in {remaining}s)")
    log_row(node_id, problems, texted)


# ---------------------------------------------------------------------------
def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(HERE / "config.json"))
    ap.add_argument("--test-sms", action="store_true",
                    help="send one test SMS using the configured provider, then exit")
    args = ap.parse_args()
    cfg = load_config(Path(args.config))

    if args.test_sms:
        send_sms(cfg, "TIRTHA SMS watcher: this is a test message.")
        print("Test SMS sent (or raised an error above).")
        return

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="tirtha-sms-watcher")

    def on_connect(c, userdata, flags, reason_code, properties=None):
        print(f"Connected to {cfg['mqtt_broker']}:{cfg['mqtt_port']} "
              f"(rc={reason_code}); subscribing to {cfg['mqtt_topic_filter']}")
        c.subscribe(cfg["mqtt_topic_filter"])

    def on_message(c, userdata, msg):
        handle_reading(cfg, msg.topic, msg.payload)

    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(cfg["mqtt_broker"], cfg.get("mqtt_port", 1883), keepalive=60)
    print("TIRTHA SMS watcher running. Ctrl+C to stop.")
    client.loop_forever()


if __name__ == "__main__":
    main()
