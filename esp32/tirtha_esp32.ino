/*
  TIRTHA ESP32 node firmware
  ==========================
  Reads water-quality sensors and:
   1) Serves a local HTML dashboard at http://<esp-ip>/        (your usual habit)
   2) Serves the same reading as JSON at http://<esp-ip>/data  (for anything on
      the same WiFi that wants to poll it directly)
   3) Publishes the same reading over MQTT to a public broker, so the TIRTHA
      app's "Live ESP (MQTT)" toggle, the sms_watcher.py script and the
      website/index.html page can all see it too - including from outside
      this WiFi network, and without needing any account or server of your own.

  MQTT topic:   tirtha/nodes/<NODE_ID>/readings
  Broker:       broker.hivemq.com : 1883   (public, anonymous, free - no signup)
  Payload:      {"node_id":"TIRTHA_N002","ph":7.12,"turbidity":0.95,
                 "temperature":25.4,"flow_rate":18.2,"device_status":"online"}

  NODE_ID must match a node already registered in the app (Admin > Nodes), or
  one you add there with "Add an ESP32 node" - that screen shows you this
  exact broker + topic.

  Libraries needed (Arduino IDE > Tools > Manage Libraries):
    - PubSubClient   (Nick O'Leary)
    - ArduinoJson    (Benoit Blanchon), v6 or v7

  Wiring (edit WATER_SENSORS below to match your actual sensors):
    - pH probe          -> analog pin PH_PIN   (via its signal-conditioning board)
    - Turbidity sensor   -> analog pin TURB_PIN
    - DS18B20 / NTC temp -> analog or OneWire pin TEMP_PIN
    - Flow sensor (pulse) -> interrupt-capable pin FLOW_PIN
  If you don't have a sensor wired in yet, leave USE_DUMMY_SENSORS = true and
  it will publish slowly-drifting plausible values, so you can test the app /
  website / SMS alerting before the hardware is fully wired up.
*/

#include <WiFi.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <WebServer.h>

// ---------------------------------------------------------------------------
// EDIT THESE
// ---------------------------------------------------------------------------
const char *WIFI_SSID     = "YOUR_WIFI_SSID";
const char *WIFI_PASSWORD = "YOUR_WIFI_PASSWORD";
const char *NODE_ID       = "TIRTHA_N002";     // must match the app's node id
const char *MQTT_BROKER   = "broker.hivemq.com";
const int   MQTT_PORT     = 1883;

const bool USE_DUMMY_SENSORS = true;  // set false once real sensors are wired

const int PH_PIN   = 34;
const int TURB_PIN = 35;
const int TEMP_PIN = 32;
const int FLOW_PIN = 27;

const unsigned long PUBLISH_INTERVAL_MS = 5000;  // how often to publish/refresh

// ---------------------------------------------------------------------------
WiFiClient espClient;
PubSubClient mqtt(espClient);
WebServer server(80);

volatile unsigned long flowPulses = 0;
void IRAM_ATTR onFlowPulse() { flowPulses++; }

struct Reading {
  float ph, turbidity, temperature, flow_rate;
  const char *device_status;
} reading;

// ---------------------------------------------------------------------------
// Sensor reading. Replace the body of readSensors() with your real formulas
// once USE_DUMMY_SENSORS is false - these are typical starting points for the
// common analog pH / turbidity breakout boards, but every board's calibration
// constants differ, so calibrate against known-good solutions before trusting
// the numbers.
// ---------------------------------------------------------------------------
void readSensors() {
  if (USE_DUMMY_SENSORS) {
    float t = millis() / 60000.0;  // minutes since boot
    reading.ph          = 7.2 + 0.15 * sin(t / 9.0);
    reading.turbidity    = 0.9 + 0.3 * sin(t / 6.0 + 1.0) + (random(0, 100) < 3 ? 2.0 : 0.0);
    reading.temperature  = 25.3 + 0.8 * sin(t / 20.0);
    reading.flow_rate    = 18.0 + 2.0 * sin(t / 4.0);
    reading.device_status = "online";
    return;
  }

  // --- pH: typical analog pH board outputs ~0-3V mapped by its own board gain ---
  int phRaw = analogRead(PH_PIN);
  float phVoltage = phRaw * (3.3 / 4095.0);
  reading.ph = 7.0 + ((2.5 - phVoltage) / 0.18);  // calibrate slope/offset for your probe

  // --- Turbidity: typical analog turbidity sensor, higher voltage = clearer water ---
  int turbRaw = analogRead(TURB_PIN);
  float turbVoltage = turbRaw * (3.3 / 4095.0);
  reading.turbidity = max(0.0f, (3.0f - turbVoltage) * 5.0f);  // calibrate against a known NTU sample

  // --- Temperature: simple analog NTC/LM35-style sensor (swap for DS18B20 + OneWire if used) ---
  int tempRaw = analogRead(TEMP_PIN);
  float tempVoltage = tempRaw * (3.3 / 4095.0);
  reading.temperature = tempVoltage * 100.0f;  // LM35: 10 mV per degree C

  // --- Flow: pulses-per-second from a hall-effect flow sensor, converted to L/min ---
  noInterrupts();
  unsigned long pulses = flowPulses;
  flowPulses = 0;
  interrupts();
  float seconds = PUBLISH_INTERVAL_MS / 1000.0;
  reading.flow_rate = (pulses / seconds) / 7.5f;  // 7.5 pulses/sec per L/min is a common YF-S201 constant

  reading.device_status = "online";
}

// ---------------------------------------------------------------------------
String readingToJson() {
  JsonDocument doc;
  doc["node_id"] = NODE_ID;
  doc["ph"] = reading.ph;
  doc["turbidity"] = reading.turbidity;
  doc["temperature"] = reading.temperature;
  doc["flow_rate"] = reading.flow_rate;
  doc["device_status"] = reading.device_status;
  String out;
  serializeJson(doc, out);
  return out;
}

// ---------------------------------------------------------------------------
// Local dashboard - the ESP-hosted HTML page at its own IP, same as before.
// ---------------------------------------------------------------------------
void handleRoot() {
  String html = R"HTML(
<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>TIRTHA Node</title>
<style>
  body{font-family:system-ui,sans-serif;background:#2E3440;color:#ECEFF4;margin:0;padding:24px}
  h1{font-size:1.2rem;color:#88C0D0;margin:0 0 4px}
  .sub{color:#A9B4C4;font-size:.85rem;margin-bottom:20px}
  .grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:12px}
  .card{background:#3B4252;border-radius:12px;padding:16px}
  .card .label{color:#A9B4C4;font-size:.8rem}
  .card .value{font-size:1.6rem;font-weight:700;margin-top:4px}
  .status{margin-top:20px;font-size:.8rem;color:#A9B4C4}
</style></head><body>
  <h1>TIRTHA - )HTML";
  html += NODE_ID;
  html += R"HTML(</h1>
  <div class="sub">Local sensor dashboard, refreshes every 5s</div>
  <div class="grid">
    <div class="card"><div class="label">pH</div><div class="value" id="ph">-</div></div>
    <div class="card"><div class="label">Turbidity (NTU)</div><div class="value" id="turb">-</div></div>
    <div class="card"><div class="label">Temperature (C)</div><div class="value" id="temp">-</div></div>
    <div class="card"><div class="label">Flow (L/min)</div><div class="value" id="flow">-</div></div>
  </div>
  <div class="status" id="status">Loading...</div>
<script>
async function tick(){
  try{
    const r = await fetch('/data'); const d = await r.json();
    ph.textContent = d.ph.toFixed(2);
    turb.textContent = d.turbidity.toFixed(2);
    temp.textContent = d.temperature.toFixed(1);
    flow.textContent = d.flow_rate.toFixed(1);
    status.textContent = 'Status: ' + d.device_status + ' - also publishing to MQTT ' +
                          'broker.hivemq.com on tirtha/nodes/' + d.node_id + '/readings';
  }catch(e){ status.textContent = 'Could not reach /data'; }
}
tick(); setInterval(tick, 5000);
</script></body></html>)HTML";
  server.send(200, "text/html", html);
}

void handleData() {
  server.send(200, "application/json", readingToJson());
}

// ---------------------------------------------------------------------------
void connectWifi() {
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  Serial.print("Connecting to WiFi");
  while (WiFi.status() != WL_CONNECTED) {
    delay(400);
    Serial.print(".");
  }
  Serial.println();
  Serial.print("WiFi connected, IP: ");
  Serial.println(WiFi.localIP());
}

void connectMqtt() {
  while (!mqtt.connected()) {
    String clientId = String("tirtha-esp32-") + NODE_ID + "-" + String(random(0xffff), HEX);
    Serial.print("Connecting to MQTT broker ");
    Serial.print(MQTT_BROKER);
    Serial.print(" as ");
    Serial.println(clientId);
    if (mqtt.connect(clientId.c_str())) {
      Serial.println("MQTT connected.");
    } else {
      Serial.print("MQTT connect failed, rc=");
      Serial.print(mqtt.state());
      Serial.println(" retrying in 3s");
      delay(3000);
    }
  }
}

unsigned long lastPublish = 0;

void setup() {
  Serial.begin(115200);
  pinMode(FLOW_PIN, INPUT_PULLUP);
  attachInterrupt(digitalPinToInterrupt(FLOW_PIN), onFlowPulse, FALLING);

  connectWifi();

  mqtt.setServer(MQTT_BROKER, MQTT_PORT);

  server.on("/", handleRoot);
  server.on("/data", handleData);
  server.begin();
  Serial.println("Local dashboard ready at http://" + WiFi.localIP().toString() + "/");

  String topic = String("tirtha/nodes/") + NODE_ID + "/readings";
  Serial.println("Will publish to MQTT topic: " + topic);
}

void loop() {
  if (WiFi.status() != WL_CONNECTED) connectWifi();
  if (!mqtt.connected()) connectMqtt();
  mqtt.loop();
  server.handleClient();

  unsigned long now = millis();
  if (now - lastPublish >= PUBLISH_INTERVAL_MS) {
    lastPublish = now;
    readSensors();
    String topic = String("tirtha/nodes/") + NODE_ID + "/readings";
    String payload = readingToJson();
    mqtt.publish(topic.c_str(), payload.c_str());
    Serial.println("Published: " + payload);
  }
}
