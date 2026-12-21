/*
  TIRTHA Sensor Node (Sender) — LoRaWAN
  ======================================
  Reads water-quality sensors and transmits readings via LoRa to the
  Receiver ESP32. No WiFi needed on this board.

  Hardware:
    - ESP32 + SX1276/SX1278 LoRa module (433 MHz or 868/915 MHz)
    - pH probe analog board          -> PH_PIN
    - Turbidity sensor               -> TURB_PIN
    - DS18B20 / NTC temperature      -> TEMP_PIN
    - Hall-effect flow sensor (pulse) -> FLOW_PIN

  Library: LoRa (Sandeep Mistry) — install via Arduino Library Manager
*/

#include <SPI.h>
#include <LoRa.h>
#include <ArduinoJson.h>

// LoRa pins — adjust for your board (TTGO, Heltec, etc.)
#define LORA_SCK   5
#define LORA_MISO  19
#define LORA_MOSI  27
#define LORA_SS    18
#define LORA_RST   14
#define LORA_DIO0  26

#define LORA_FREQ  433E6  // 433 MHz band (India); change for your region

const char *NODE_ID = "TIRTHA_N002";

const bool USE_DUMMY_SENSORS = true;

const int PH_PIN   = 34;
const int TURB_PIN = 35;
const int TEMP_PIN = 32;
const int FLOW_PIN = 33;

const unsigned long TX_INTERVAL_MS = 5000;

volatile unsigned long flowPulses = 0;
void IRAM_ATTR onFlowPulse() { flowPulses++; }

struct Reading {
  float ph, turbidity, temperature, flow_rate;
} reading;

void readSensors() {
  if (USE_DUMMY_SENSORS) {
    float t = millis() / 60000.0;
    reading.ph          = 7.2 + 0.15 * sin(t / 9.0);
    reading.turbidity   = 0.9 + 0.3 * sin(t / 6.0 + 1.0) + (random(0, 100) < 3 ? 2.0 : 0.0);
    reading.temperature = 25.3 + 0.8 * sin(t / 20.0);
    reading.flow_rate   = 18.0 + 2.0 * sin(t / 4.0);
    return;
  }

  int phRaw = analogRead(PH_PIN);
  float phV = phRaw * (3.3 / 4095.0);
  reading.ph = 7.0 + ((2.5 - phV) / 0.18);

  int turbRaw = analogRead(TURB_PIN);
  float turbV = turbRaw * (3.3 / 4095.0);
  reading.turbidity = max(0.0f, (3.0f - turbV) * 5.0f);

  int tempRaw = analogRead(TEMP_PIN);
  float tempV = tempRaw * (3.3 / 4095.0);
  reading.temperature = tempV * 100.0f;

  noInterrupts();
  unsigned long pulses = flowPulses;
  flowPulses = 0;
  interrupts();
  reading.flow_rate = (pulses / (TX_INTERVAL_MS / 1000.0)) / 7.5f;
}

void setup() {
  Serial.begin(115200);
  pinMode(FLOW_PIN, INPUT_PULLUP);
  attachInterrupt(digitalPinToInterrupt(FLOW_PIN), onFlowPulse, FALLING);

  SPI.begin(LORA_SCK, LORA_MISO, LORA_MOSI, LORA_SS);
  LoRa.setPins(LORA_SS, LORA_RST, LORA_DIO0);

  if (!LoRa.begin(LORA_FREQ)) {
    Serial.println("LoRa init failed!");
    while (1);
  }

  LoRa.setSpreadingFactor(7);
  LoRa.setSignalBandwidth(125E3);
  LoRa.setCodingRate4(5);
  LoRa.setTxPower(17);

  Serial.print("TIRTHA Sender [");
  Serial.print(NODE_ID);
  Serial.println("] ready — transmitting via LoRa");
}

unsigned long lastTx = 0;

void loop() {
  unsigned long now = millis();
  if (now - lastTx < TX_INTERVAL_MS) return;
  lastTx = now;

  readSensors();

  JsonDocument doc;
  doc["node_id"]     = NODE_ID;
  doc["ph"]          = reading.ph;
  doc["turbidity"]   = reading.turbidity;
  doc["temperature"] = reading.temperature;
  doc["flow_rate"]   = reading.flow_rate;

  String payload;
  serializeJson(doc, payload);

  LoRa.beginPacket();
  LoRa.print(payload);
  LoRa.endPacket();

  Serial.print("TX: ");
  Serial.println(payload);
}
