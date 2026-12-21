# Live ESP32 data + SMS alerts

This adds a real-hardware path alongside the sample-data simulator: an ESP32
publishes real sensor readings, the app and a website can both show them
live, and a small script texts you when a reading is not ideal.

## How the pieces fit together

```
   ESP32 sensors          broker.hivemq.com            your devices
  ┌───────────────┐       (public, free, no         ┌──────────────────┐
  │ reads sensors │──MQTT─│   account needed)  ──────│ TIRTHA app        │
  │ every 5s      │       │ topic:              ──┬──│ (Live ESP toggle) │
  │               │──HTTP─┤ tirtha/nodes/<id>/   │  └──────────────────┘
  │ local         │ (LAN) │ readings             │  ┌──────────────────┐
  │ dashboard at  │       │                      ├──│ website/index.html│
  │ its own IP    │       │                      │  │ (no server needed)│
  └───────────────┘       └──────────────────────┘  └──────────────────┘
                                   │
                                   └───MQTT──┬──────────────────────────┐
                                              │ alerts/sms_watcher.py    │
                                              │ (runs on a PC/laptop,    │
                                              │  texts you when a        │
                                              │  reading is not ideal)   │
                                              └──────────────────────────┘
```

Nothing new to pay for or sign up to for the data path itself: the public
HiveMQ broker (`broker.hivemq.com:1883`, or `wss://broker.hivemq.com:8884/mqtt`
for the website) accepts anonymous publish/subscribe. This is in fact the
broker TIRTHA's own data model already names (`store.mqtt_broker`,
`store.mqtt_topic_prefix`) - this just wires it up for real.

SMS is the one piece that needs an account, because sending a real text
message needs a telecom API - that cost and setup is unavoidable, whichever
provider you pick.

## 1. Flash the ESP32

Open `esp32/tirtha_esp32.ino` in the Arduino IDE.

1. Install libraries: **PubSubClient** and **ArduinoJson** (Library Manager).
2. Edit the top of the file: your WiFi `WIFI_SSID` / `WIFI_PASSWORD`, and
   `NODE_ID` (must match a node already in the app - see Admin > Nodes >
   "Add an ESP32 node", which shows you the broker and topic).
3. Wire your real sensors to the pins at the top (`PH_PIN`, `TURB_PIN`,
   `TEMP_PIN`, `FLOW_PIN`) and set `USE_DUMMY_SENSORS = false` once they're
   connected and calibrated. Leave it `true` to test everything else first
   with plausible made-up numbers.
4. Flash it. The serial monitor prints its local IP (your usual dashboard,
   unchanged, at `http://<that-ip>/`) and confirms it is publishing to MQTT.

## 2. Turn on Live ESP mode in the app

Admin > Settings > **Live ESP (MQTT)** > flip the switch on. It listens on
`tirtha/nodes/+/readings` and updates whichever registered node IDs publish.
It's mutually exclusive with Sample data - turning one on turns the other
off. A node that stops publishing for 90 seconds is marked offline
automatically, same as a real heartbeat loss.

## 3. Open the website (optional, no server needed)

`website/index.html` is a single static file. Double-click it, or host it
anywhere (GitHub Pages, Netlify, a USB stick) - it connects straight to the
same public broker over a browser WebSocket and needs nothing else.

## 4. Run the SMS watcher

```
cd alerts
pip install paho-mqtt requests
cp config.example.json config.json
# edit config.json: your phone number(s) and one provider's API key
python3 sms_watcher.py
```

Pick a provider in `config.json`:

- **Fast2SMS** (`fast2sms.com`) - Indian numbers, has a free quota, quickest
  to set up for a demo (no separate phone number to buy).
- **Twilio** (`twilio.com`) - works worldwide, free trial credit, needs a
  Twilio phone number.

It checks every reading against the same limits the app itself uses to call
something Warning/Critical (pH 6.5-8.5, turbidity up to 5.0 NTU, temperature
10-35°C, flow at least 2.0 L/min, device status "online"), and texts you once
per problem, with a 15-minute cooldown so an ongoing issue doesn't spam you -
adjustable in `config.json`. Every check is also logged to
`alerts/alerts_log.csv`. Run `python3 sms_watcher.py --test-sms` once first
to confirm your provider account is wired up correctly.

## Why SMS isn't sent from the app itself

Sending a real SMS from an Android app needs the device's own telecom
permission and a native Android API, which can't be added by patching the
compiled app the way this project's APK has been built so far (that would
need rebuilding the Flutter shell from source with a new plugin). Running
the watcher on a PC/laptop/Raspberry Pi avoids that, and is also the more
robust choice for a competition demo: the alerting keeps working even if the
phone with the app on it is off or out of signal.

## Known limits

- None of this (ESP32 sketch, app's MQTT client, website, SMS watcher) has
  been tested against the real public broker or real hardware from this
  environment - only against a small local test broker written for this
  session, which implements just enough of MQTT 3.1.1 to validate the
  protocol framing and the store wiring. Test on your own WiFi before the
  competition.
- The app's live listener runs on a background thread; like most background
  work on Android, it may pause if the app is minimized for a long time.
  Keep the app open during a live demo.
- Plain MQTT (port 1883, no TLS) is used by default for simplicity. If your
  campus WiFi blocks that port, switch the broker in the app's Settings
  card to one you can reach, or ask IT to allow outbound 1883.
