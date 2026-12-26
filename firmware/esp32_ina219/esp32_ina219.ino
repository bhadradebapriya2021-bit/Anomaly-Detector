#include <Wire.h>
#include <Adafruit_INA219.h>
#include <math.h>

// Default ESP32 I2C pins. Change for boards with different pin assignments.
constexpr int SDA_PIN = 21;
constexpr int SCL_PIN = 22;
Adafruit_INA219 ina219(0x40);
char deviceId[32];
uint32_t lastSampleMs = 0;
float lastPowerW = 0;
double energyWh = 0;
bool havePrevious = false;

void setup() {
  Serial.begin(115200);
  uint64_t id = ESP.getEfuseMac();
  snprintf(deviceId, sizeof(deviceId), "esp32-ina-%04X%08X",
           (uint16_t)(id >> 32), (uint32_t)id);
  Wire.begin(SDA_PIN, SCL_PIN);
  if (!ina219.begin()) {
    Serial.println("INA219 initialization failed");
    while (true) delay(1000);
  }
  // Use the calibration appropriate to the actual breakout and shunt.
  ina219.setCalibration_32V_2A();
}

void loop() {
  uint32_t now = millis();
  Wire.beginTransmission(0x40);
  if (Wire.endTransmission() != 0) {
    havePrevious = false;
    Serial.println("INA219 not responding");
    delay(1000);
    return;
  }
  float voltage = ina219.getBusVoltage_V();
  float current = ina219.getCurrent_mA() / 1000.0f;
  if (!isfinite(voltage) || !isfinite(current) ||
      voltage < 0 || voltage > 26 || current < 0 || current > 2) {
    havePrevious = false;
    Serial.println("INA219 reading outside configured range");
    delay(1000);
    return;
  }
  float power = voltage * current;
  uint32_t elapsed = now - lastSampleMs;
  if (havePrevious && elapsed > 0 && elapsed <= 5000) {
    energyWh += (lastPowerW + power) * 0.5 * elapsed / 3600000.0;
  }
  havePrevious = true;
  lastSampleMs = now;
  lastPowerW = power;
  // USB serial only. Operating state is configured independently in the app.
  Serial.printf("DC_ENERGY_V1 {\"device_id\":\"%s\",\"voltage_v\":%.4f,"
                "\"current_a\":%.5f,\"energy_wh\":%.6f,\"uptime_ms\":%lu}\n",
                deviceId, voltage, current, energyWh, (unsigned long)now);
  delay(1000);
}
