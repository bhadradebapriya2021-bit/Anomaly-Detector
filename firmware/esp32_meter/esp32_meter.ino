#include <WiFi.h>
#include <HTTPClient.h>
#include <PZEM004Tv30.h>

// Set these to your Wi-Fi and the computer running app.py.
const char* WIFI_SSID = "YOUR_WIFI";
const char* WIFI_PASSWORD = "YOUR_PASSWORD";
const char* SERVER_URL = "http://192.168.1.100:8000/api/readings";
char METER_ID[32];
const bool ENABLE_WIFI_UPLOAD = false;
// UART pins refer to ESP32 RX and TX. Use a suitable isolated/level-safe interface.
PZEM004Tv30 meter(Serial2, 16, 17);

void setup() {
  Serial.begin(115200);
  uint64_t chipId = ESP.getEfuseMac();
  snprintf(METER_ID, sizeof(METER_ID), "esp32-%04X%08X",
           (uint16_t)(chipId >> 32), (uint32_t)chipId);
  if (ENABLE_WIFI_UPLOAD) {
    WiFi.mode(WIFI_STA);
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  }
}

void loop() {
  float voltage = meter.voltage();
  float current = meter.current();
  float power = meter.power();
  float energy = meter.energy();
  float frequency = meter.frequency();
  float pf = meter.pf();
  if (isnan(voltage) || isnan(current) || isnan(power) ||
      isnan(energy) || isnan(frequency) || isnan(pf)) {
    Serial.println("Meter read failed");
    delay(3000);
    return;
  }
  char body[320];
  snprintf(body, sizeof(body),
    "{\"source\":\"%s\",\"voltage\":%.2f,\"current\":%.3f,\"power\":%.2f,"
    "\"energy\":%.6f,\"frequency\":%.2f,\"power_factor\":%.2f}",
    METER_ID, voltage, current, power, energy, frequency, pf);
  Serial.print("ENERGY_V1 ");
  Serial.println(body);
  if (!ENABLE_WIFI_UPLOAD || WiFi.status() != WL_CONNECTED) {
    delay(2000);
    return;
  }
  WiFiClient client;
  HTTPClient http;
  if (http.begin(client, SERVER_URL)) {
    http.setTimeout(4000);
    http.addHeader("Content-Type", "application/json");
    int code = http.POST(String(body));
    Serial.printf("Upload status: %d\n", code);
    http.end();
  }
  delay(2000);
}
