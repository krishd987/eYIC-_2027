/*
  Integrated Water Monitoring System - ESP32 DevKit (30-pin)
  One sketch for both boards. Set DEVICE_ROLE before uploading.
    ROLE_NODE     : pH + flow + temperature + turbidity + LoRa TX
    ROLE_RECEIVER : LoRa RX, prints to Serial Monitor
  Libraries: RadioLib 7.2.1, OneWire, DallasTemperature
  Serial Monitor: 115200 baud
*/
#define ROLE_NODE      1
#define ROLE_RECEIVER  2
#define DEVICE_ROLE    ROLE_NODE     // <-- change for the second board

#include <RadioLib.h>
#include <OneWire.h>
#include <DallasTemperature.h>

// ---------- LoRa (identical on both boards) ----------
#define LORA_NSS        17
#define LORA_DIO0       14
#define LORA_RST        13
#define LORA_DIO1       27
#define LORA_FREQ       433.0   // MHz
#define LORA_BW         125.0   // kHz
#define LORA_SF         9
#define LORA_CR         7       // 4/7
#define LORA_SYNC_WORD  0x12
#define LORA_TX_POWER   17      // dBm
// SPI: SCK=18, MISO=19, MOSI=23 (default VSPI)

SX1278 radio = new Module(LORA_NSS, LORA_DIO0, LORA_RST, LORA_DIO1);

void initLoRa() {
  int state = radio.begin(LORA_FREQ, LORA_BW, LORA_SF, LORA_CR,
                          LORA_SYNC_WORD, LORA_TX_POWER);
  if (state != RADIOLIB_ERR_NONE) {
    Serial.printf("LoRa init failed, code: %d\n", state);
    while (true) delay(1000);
  }
  Serial.println("SX1278 initialized");
}

#if DEVICE_ROLE == ROLE_NODE
// =================== SENSOR NODE ===================
const int TEMP_PIN     = 35;   // DS18B20 / temperature signal
const int PH_PIN       = 32;   // pH signal
const int FLOW_PIN     = 26;   // flow sensor signal
const int TURB_A_PIN   = 33;   // turbidity analog
const int TURB_D_PIN   = 25;   // turbidity digital

// Timing
const unsigned long SAMPLE_MS = 1000;   // flow + temperature
const unsigned long SEND_MS   = 5000;   // pH + turbidity + LoRa send

// pH calibration (module output volts, after divider correction)
const float DIVIDER_RATIO = 1.5;
float CAL_V7 = 2.50;           // reading in pH 7.00 buffer
float CAL_V4 = 3.05;           // reading in pH 4.00 buffer
const int PH_SAMPLES = 20;

// Flow calibration
const float HZ_PER_LPM       = 4.5;
const float PULSES_PER_LITRE = HZ_PER_LPM * 60.0;

OneWire oneWire(TEMP_PIN);
DallasTemperature tempSensor(&oneWire);

volatile uint32_t pulseCount = 0;
portMUX_TYPE mux = portMUX_INITIALIZER_UNLOCKED;

uint32_t totalPulses = 0;
uint32_t packetNo = 0;
unsigned long lastSample = 0, lastSend = 0;
float flowLPM = 0, totalLitres = 0;
float tempC = DEVICE_DISCONNECTED_C;

void IRAM_ATTR onPulse() {
  portENTER_CRITICAL_ISR(&mux);
  pulseCount++;
  portEXIT_CRITICAL_ISR(&mux);
}

void updateFlow(unsigned long elapsedMs) {
  portENTER_CRITICAL(&mux);
  uint32_t pulses = pulseCount;
  pulseCount = 0;
  portEXIT_CRITICAL(&mux);

  flowLPM = (pulses * 1000.0 / elapsedMs) / HZ_PER_LPM;
  totalPulses += pulses;
  totalLitres = totalPulses / PULSES_PER_LITRE;
}

// Collect the previous conversion, then start the next one (non-blocking)
void updateTemperature() {
  tempC = tempSensor.getTempCByIndex(0);
  tempSensor.requestTemperatures();
}

float readPH(float &volts) {
  int buf[PH_SAMPLES];
  for (int i = 0; i < PH_SAMPLES; i++) {
    buf[i] = analogReadMilliVolts(PH_PIN);
    delay(10);
  }
  for (int i = 0; i < PH_SAMPLES - 1; i++)
    for (int j = i + 1; j < PH_SAMPLES; j++)
      if (buf[i] > buf[j]) { int t = buf[i]; buf[i] = buf[j]; buf[j] = t; }

  long sum = 0;
  for (int i = 4; i < PH_SAMPLES - 4; i++) sum += buf[i];
  volts = (sum / (float)(PH_SAMPLES - 8)) / 1000.0 * DIVIDER_RATIO;

  float slope = (7.0 - 4.0) / (CAL_V7 - CAL_V4);
  return constrain(7.0 + slope * (volts - CAL_V7), 0.0, 14.0);
}

// Sensor output voltage (uncalibrated, NOT in NTU).
// On common analog modules, cloudier water gives a LOWER voltage.
float readTurbidityVolts() {
  long sum = 0;
  for (int i = 0; i < 20; i++) {
    sum += analogReadMilliVolts(TURB_A_PIN);
    delay(5);
  }
  return (sum / 20.0) / 1000.0 * DIVIDER_RATIO;   // same 10k/20k divider
}

void sendReadings() {
  float phVolts;
  float ph = readPH(phVolts);
  float turbVolts = readTurbidityVolts();

  String tempText = (tempC == DEVICE_DISCONNECTED_C) ? String("ERR") : String(tempC, 2);

  String msg = "#" + String(packetNo++) +
               " T=" + tempText + "C" +
               " pH=" + String(ph, 2) +
               " TurbV=" + String(turbVolts, 2) + "V" +
               " Flow=" + String(flowLPM, 2) + "L/min" +
               " Total=" + String(totalLitres, 3) + "L";

  Serial.println(msg);
  Serial.printf("   pH voltage: %.3f V\n", phVolts);   // needed for calibration

  int state = radio.transmit(msg);
  if (state == RADIOLIB_ERR_NONE) Serial.println("   LoRa: sent");
  else Serial.printf("   LoRa: TX failed, code %d\n", state);
}

void setup() {
  Serial.begin(115200);
  delay(500);
  Serial.println("Sensor node starting...");

  analogReadResolution(12);
  analogSetAttenuation(ADC_11db);

  pinMode(FLOW_PIN, INPUT);
  attachInterrupt(digitalPinToInterrupt(FLOW_PIN), onPulse, FALLING);

  tempSensor.begin();
  tempSensor.setWaitForConversion(false);
  tempSensor.requestTemperatures();
  Serial.printf("DS18B20 found: %d\n", tempSensor.getDeviceCount());

  initLoRa();
  lastSample = lastSend = millis();
}

void loop() {
  unsigned long now = millis();

  if (now - lastSample >= SAMPLE_MS) {
    updateFlow(now - lastSample);
    lastSample = now;
    updateTemperature();
  }

  if (now - lastSend >= SEND_MS) {
    lastSend = now;
    sendReadings();
  }
}

#else
// =================== RECEIVER ===================
void setup() {
  Serial.begin(115200);
  delay(500);
  Serial.println("LoRa receiver starting...");
  initLoRa();
}

void loop() {
  String received;
  int state = radio.receive(received);

  if (state == RADIOLIB_ERR_NONE) {
    Serial.println("Received: " + received);
    Serial.printf("RSSI: %.1f dBm   SNR: %.1f dB\n----------------------\n",
                  radio.getRSSI(), radio.getSNR());
  } else if (state == RADIOLIB_ERR_CRC_MISMATCH) {
    Serial.println("Corrupted packet (CRC error)");
  } else if (state != RADIOLIB_ERR_RX_TIMEOUT) {
    Serial.printf("RX failed, code: %d\n", state);
  }
}
#endif
