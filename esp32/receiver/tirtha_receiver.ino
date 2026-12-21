/*
  TIRTHA Receiver Node — LoRa + WiFi + MQTT + Dashboard
  ======================================================
  Receives sensor readings via LoRa from the Sender ESP32, then:
    1) Serves the full TIRTHA dashboard at http://<esp-ip>/
       (upload data/index.html to SPIFFS via Arduino IDE > Tools > ESP32 Sketch Data Upload)
    2) Serves JSON readings at http://<esp-ip>/api/readings
    3) Publishes each reading to MQTT so the TIRTHA Flet app, sms_watcher
       and website can all see it remotely.

  Hardware:
    - ESP32 + SX1276/SX1278 LoRa module (same frequency as sender)
    - WiFi connection (for MQTT and local dashboard access)

  Libraries:
    - LoRa (Sandeep Mistry)
    - PubSubClient (Nick O'Leary)
    - ArduinoJson (Benoit Blanchon), v6 or v7
    - SPIFFS (built-in)
*/

#include <WiFi.h>
#include <WebServer.h>
#include <SPIFFS.h>
#include <SPI.h>
#include <LoRa.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>

// LoRa pins — must match sender's frequency and board layout
#define LORA_SCK   5
#define LORA_MISO  19
#define LORA_MOSI  27
#define LORA_SS    18
#define LORA_RST   14
#define LORA_DIO0  26

#define LORA_FREQ  433E6

// WiFi credentials
const char *WIFI_SSID     = "YOUR_WIFI_SSID";
const char *WIFI_PASSWORD = "YOUR_WIFI_PASSWORD";

// MQTT broker
const char *MQTT_BROKER = "broker.hivemq.com";
const int   MQTT_PORT   = 1883;

const unsigned long STALE_TIMEOUT_MS = 30000;

WiFiClient espClient;
PubSubClient mqtt(espClient);
WebServer server(80);

struct NodeData {
  String node_id;
  float ph, turbidity, temperature, flow_rate;
  unsigned long lastSeenMs;
  bool valid;
};

#define MAX_NODES 8
NodeData nodes[MAX_NODES];
int nodeCount = 0;

int findOrCreateNode(const String &id) {
  for (int i = 0; i < nodeCount; i++) {
    if (nodes[i].node_id == id) return i;
  }
  if (nodeCount < MAX_NODES) {
    nodes[nodeCount].node_id = id;
    nodes[nodeCount].valid = false;
    return nodeCount++;
  }
  return 0;
}

// Serve the SPIFFS-hosted dashboard
void handleRoot() {
  File f = SPIFFS.open("/index.html", "r");
  if (!f) {
    server.send(500, "text/plain", "Dashboard not found — upload data/index.html to SPIFFS");
    return;
  }
  server.streamFile(f, "text/html");
  f.close();
}

// JSON API endpoint that the dashboard JS polls
void handleApiReadings() {
  JsonDocument doc;
  JsonArray arr = doc["nodes"].to<JsonArray>();

  unsigned long now = millis();
  for (int i = 0; i < nodeCount; i++) {
    if (!nodes[i].valid) continue;
    JsonObject obj = arr.add<JsonObject>();
    obj["node_id"]     = nodes[i].node_id;
    obj["ph"]          = nodes[i].ph;
    obj["turbidity"]   = nodes[i].turbidity;
    obj["temperature"] = nodes[i].temperature;
    obj["flow_rate"]   = nodes[i].flow_rate;
    obj["connected"]   = (now - nodes[i].lastSeenMs) < STALE_TIMEOUT_MS;
    obj["last_seen_ms"] = nodes[i].lastSeenMs;
  }

  String out;
  serializeJson(doc, out);
  server.send(200, "application/json", out);
}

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
    String clientId = "tirtha-receiver-" + String(random(0xffff), HEX);
    Serial.print("Connecting to MQTT... ");
    if (mqtt.connect(clientId.c_str())) {
      Serial.println("connected.");
    } else {
      Serial.print("failed rc=");
      Serial.println(mqtt.state());
      delay(3000);
    }
  }
}

void processLoRaPacket(String &payload) {
  JsonDocument doc;
  if (deserializeJson(doc, payload)) {
    Serial.println("LoRa: bad JSON");
    return;
  }

  String nodeId = doc["node_id"] | "UNKNOWN";
  int idx = findOrCreateNode(nodeId);

  nodes[idx].ph          = doc["ph"]          | 0.0f;
  nodes[idx].turbidity   = doc["turbidity"]   | 0.0f;
  nodes[idx].temperature = doc["temperature"] | 0.0f;
  nodes[idx].flow_rate   = doc["flow_rate"]   | 0.0f;
  nodes[idx].lastSeenMs  = millis();
  nodes[idx].valid       = true;

  // Forward to MQTT
  String topic = "tirtha/nodes/" + nodeId + "/readings";

  JsonDocument mqttDoc;
  mqttDoc["node_id"]       = nodeId;
  mqttDoc["ph"]            = nodes[idx].ph;
  mqttDoc["turbidity"]     = nodes[idx].turbidity;
  mqttDoc["temperature"]   = nodes[idx].temperature;
  mqttDoc["flow_rate"]     = nodes[idx].flow_rate;
  mqttDoc["device_status"] = "online";

  String mqttPayload;
  serializeJson(mqttDoc, mqttPayload);
  mqtt.publish(topic.c_str(), mqttPayload.c_str());

  Serial.print("LoRa RX → MQTT: ");
  Serial.println(mqttPayload);
}

void setup() {
  Serial.begin(115200);

  if (!SPIFFS.begin(true)) {
    Serial.println("SPIFFS mount failed");
  }

  SPI.begin(LORA_SCK, LORA_MISO, LORA_MOSI, LORA_SS);
  LoRa.setPins(LORA_SS, LORA_RST, LORA_DIO0);
  if (!LoRa.begin(LORA_FREQ)) {
    Serial.println("LoRa init failed!");
    while (1);
  }
  LoRa.setSpreadingFactor(7);
  LoRa.setSignalBandwidth(125E3);
  LoRa.setCodingRate4(5);
  Serial.println("LoRa receiver ready");

  connectWifi();
  mqtt.setServer(MQTT_BROKER, MQTT_PORT);

  server.on("/", handleRoot);
  server.on("/api/readings", handleApiReadings);
  server.begin();
  Serial.println("Dashboard: http://" + WiFi.localIP().toString() + "/");
}

void loop() {
  if (WiFi.status() != WL_CONNECTED) connectWifi();
  if (!mqtt.connected()) connectMqtt();
  mqtt.loop();
  server.handleClient();

  int packetSize = LoRa.parsePacket();
  if (packetSize) {
    String incoming;
    while (LoRa.available()) {
      incoming += (char)LoRa.read();
    }
    processLoRaPacket(incoming);
  }
}
