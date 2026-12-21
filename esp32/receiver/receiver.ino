/*
  TIRTHA Receiver — LoRa + WiFi + HTML Dashboard + MQTT (App)
  ============================================================
  Receives sensor readings via LoRa from the Sender ESP32, then:
    1) Serves the TIRTHA dashboard at http://<esp-ip>/
       (upload data/index.html to SPIFFS via Arduino IDE)
    2) Serves JSON at http://<esp-ip>/api/readings (dashboard polls this)
    3) Publishes to MQTT so the TIRTHA Flet app sees live data

  Parses sender format: "#0 T=25.30C pH=7.12 TurbV=2.45V Flow=18.20L/min Total=1.234L"

  Hardware: ESP32 DevKit 30-pin + SX1278 LoRa (433 MHz)
  Libraries: RadioLib 7.2.1, PubSubClient, ArduinoJson, SPIFFS (built-in)
  Serial Monitor: 115200 baud

  Pin Map (LoRa only — same as sender):
    LoRa SX1278:  NSS=17, RST=13, DIO0=14, DIO1=27
                  SCK=18, MISO=19, MOSI=23 (default VSPI)
*/

#include <WiFi.h>
#include <WebServer.h>
#include <SPIFFS.h>
#include <RadioLib.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>

// ---------- LoRa (must match sender) ----------
#define LORA_NSS        17
#define LORA_DIO0       14
#define LORA_RST        13
#define LORA_DIO1       27
#define LORA_FREQ       433.0
#define LORA_BW         125.0
#define LORA_SF         9
#define LORA_CR         7
#define LORA_SYNC_WORD  0x12
#define LORA_TX_POWER   17

SX1278 radio = new Module(LORA_NSS, LORA_DIO0, LORA_RST, LORA_DIO1);

// ---------- WiFi ----------
const char *WIFI_SSID     = "YOUR_WIFI_SSID";
const char *WIFI_PASSWORD = "YOUR_WIFI_PASSWORD";

// ---------- MQTT (for the Flet app) ----------
const char *MQTT_BROKER = "broker.hivemq.com";
const int   MQTT_PORT   = 1883;
const char *NODE_ID     = "TIRTHA_N002";

const unsigned long STALE_MS = 30000;

WiFiClient espClient;
PubSubClient mqtt(espClient);
WebServer server(80);

// ---------- Latest reading from sender ----------
struct Reading {
  float ph, turbidity_v, temperature, flow_rate, total_litres;
  unsigned long lastSeenMs;
  int rssi;
  float snr;
  bool valid;
} latest = {0, 0, 0, 0, 0, 0, 0, 0, false};

// Parse sender string format
bool parseSenderMsg(const String &msg) {
  int idx;

  idx = msg.indexOf("T=");
  if (idx >= 0) {
    String val = msg.substring(idx + 2);
    latest.temperature = val.startsWith("ERR") ? -999 : val.toFloat();
  }

  idx = msg.indexOf("pH=");
  if (idx >= 0) latest.ph = msg.substring(idx + 3).toFloat();

  idx = msg.indexOf("TurbV=");
  if (idx >= 0) latest.turbidity_v = msg.substring(idx + 6).toFloat();

  idx = msg.indexOf("Flow=");
  if (idx >= 0) latest.flow_rate = msg.substring(idx + 5).toFloat();

  idx = msg.indexOf("Total=");
  if (idx >= 0) latest.total_litres = msg.substring(idx + 6).toFloat();

  latest.lastSeenMs = millis();
  latest.rssi = (int)radio.getRSSI();
  latest.snr = radio.getSNR();
  latest.valid = true;
  return true;
}

// ---------- Web: serve dashboard HTML from SPIFFS ----------
void handleRoot() {
  File f = SPIFFS.open("/index.html", "r");
  if (!f) {
    server.send(500, "text/plain",
      "Dashboard not found. Upload data/index.html to SPIFFS:\n"
      "Arduino IDE > Tools > ESP32 Sketch Data Upload");
    return;
  }
  server.streamFile(f, "text/html");
  f.close();
}

// ---------- Web: JSON API for the dashboard ----------
void handleApiReadings() {
  JsonDocument doc;
  JsonArray arr = doc["nodes"].to<JsonArray>();

  if (latest.valid) {
    unsigned long now = millis();
    JsonObject obj = arr.add<JsonObject>();
    obj["node_id"]      = NODE_ID;
    obj["ph"]           = latest.ph;
    obj["turbidity"]    = latest.turbidity_v;
    obj["temperature"]  = latest.temperature;
    obj["flow_rate"]    = latest.flow_rate;
    obj["total_litres"] = latest.total_litres;
    obj["connected"]    = (now - latest.lastSeenMs) < STALE_MS;
    obj["rssi"]         = latest.rssi;
    obj["snr"]          = latest.snr;
  }

  String out;
  serializeJson(doc, out);
  server.send(200, "application/json", out);
}

// ---------- MQTT: publish for the Flet app ----------
void publishMqtt() {
  if (!latest.valid) return;

  String topic = "tirtha/nodes/" + String(NODE_ID) + "/readings";

  JsonDocument doc;
  doc["node_id"]       = NODE_ID;
  doc["ph"]            = latest.ph;
  doc["turbidity"]     = latest.turbidity_v;
  doc["temperature"]   = latest.temperature;
  doc["flow_rate"]     = latest.flow_rate;
  doc["device_status"] = "online";

  String payload;
  serializeJson(doc, payload);
  mqtt.publish(topic.c_str(), payload.c_str());
}

// ---------- Connectivity ----------
void connectWifi() {
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  Serial.print("Connecting to WiFi");
  while (WiFi.status() != WL_CONNECTED) {
    delay(400);
    Serial.print(".");
  }
  Serial.println();
  Serial.print("IP: ");
  Serial.println(WiFi.localIP());
}

void connectMqtt() {
  while (!mqtt.connected()) {
    String id = "tirtha-rx-" + String(random(0xffff), HEX);
    if (mqtt.connect(id.c_str())) {
      Serial.println("MQTT connected");
    } else {
      Serial.printf("MQTT failed rc=%d, retrying...\n", mqtt.state());
      delay(3000);
    }
  }
}

// ---------- Setup ----------
void setup() {
  Serial.begin(115200);
  delay(500);
  Serial.println("TIRTHA Receiver starting...");

  // SPIFFS for dashboard HTML
  if (!SPIFFS.begin(true)) Serial.println("SPIFFS mount failed");

  // LoRa init
  int state = radio.begin(LORA_FREQ, LORA_BW, LORA_SF, LORA_CR,
                          LORA_SYNC_WORD, LORA_TX_POWER);
  if (state != RADIOLIB_ERR_NONE) {
    Serial.printf("LoRa init failed: %d\n", state);
    while (true) delay(1000);
  }
  Serial.println("SX1278 initialized — listening");

  // WiFi + MQTT
  connectWifi();
  mqtt.setServer(MQTT_BROKER, MQTT_PORT);

  // Web server
  server.on("/", handleRoot);
  server.on("/api/readings", handleApiReadings);
  server.begin();

  Serial.println("Dashboard: http://" + WiFi.localIP().toString() + "/");
  Serial.println("MQTT topic: tirtha/nodes/" + String(NODE_ID) + "/readings");
}

// ---------- Main loop ----------
void loop() {
  if (WiFi.status() != WL_CONNECTED) connectWifi();
  if (!mqtt.connected()) connectMqtt();
  mqtt.loop();
  server.handleClient();

  // Check for LoRa packets from sender
  String received;
  int state = radio.receive(received);

  if (state == RADIOLIB_ERR_NONE) {
    Serial.println("RX: " + received);
    Serial.printf("RSSI: %.1f dBm  SNR: %.1f dB\n",
                  radio.getRSSI(), radio.getSNR());

    if (parseSenderMsg(received)) {
      publishMqtt();
      Serial.println("-> MQTT published, dashboard updated");
    }
  } else if (state == RADIOLIB_ERR_CRC_MISMATCH) {
    Serial.println("CRC error — corrupted packet");
  } else if (state != RADIOLIB_ERR_RX_TIMEOUT) {
    Serial.printf("RX error: %d\n", state);
  }
}
