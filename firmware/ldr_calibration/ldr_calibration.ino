// RP2040-Zero desktop gadget V2: standalone photoresistor calibration.
// GP26: junction of LDR to 3.3 V and 47k resistor to GND.
// GP0 SDA, GP1 SCL; GP2 (back button) to GND resets observed range.
// No Windows telemetry service required. OLED contrast remains fixed.

#include <Arduino.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>

constexpr uint8_t LDR_PIN = 26;
constexpr uint8_t RESET_PIN = 2;
constexpr uint8_t OLED_ROTATION = 0; // Set to 2 if mounted upside down.
constexpr float ADC_REFERENCE = 3.3f; // Nominal ADC reference voltage.
Adafruit_SSD1306 display(128, 64, &Wire, -1);

int minAdc = 4095;
int maxAdc = 0;
bool oledReady = false;

void setup() {
    Serial.begin(115200);
    analogReadResolution(12);
    pinMode(RESET_PIN, INPUT_PULLUP);
    Wire.setSDA(0);
    Wire.setSCL(1);
    Wire.begin();

    uint8_t address = 0;
    Wire.beginTransmission(0x3C);
    if (Wire.endTransmission() == 0) address = 0x3C;
    else {
        Wire.beginTransmission(0x3D);
        if (Wire.endTransmission() == 0) address = 0x3D;
    }
    if (address) oledReady = display.begin(SSD1306_SWITCHCAPVCC, address, false, false);
    if (oledReady) {
        display.setRotation(OLED_ROTATION);
        display.setTextColor(SSD1306_WHITE);
        display.setTextWrap(false);
        display.ssd1306_command(SSD1306_SETCONTRAST);
        display.ssd1306_command(255);
    }
}

void loop() {
    // Average eight readings to reduce ADC noise without slowing response.
    uint32_t total = 0;
    for (int i = 0; i < 8; ++i) total += analogRead(LDR_PIN);
    int adc = total / 8;
    float voltage = adc * ADC_REFERENCE / 4095.0f;

    if (digitalRead(RESET_PIN) == LOW) {
        minAdc = adc;
        maxAdc = adc;
    }
    if (adc < minAdc) minAdc = adc;
    if (adc > maxAdc) maxAdc = adc;

    if (oledReady) {
        display.clearDisplay();
        display.setTextSize(1);
        display.setCursor(19, 4);
        display.print("LDR CALIBRATION"); // Yellow region.

        display.setTextSize(2);
        display.setCursor(0, 20);
        display.print("ADC ");
        display.print(adc);

        display.setTextSize(1);
        display.setCursor(0, 39);
        display.print("Voltage: ");
        display.print(voltage, 3);
        display.print(" V");

        display.setCursor(0, 53);
        display.print("LO:");
        display.print(minAdc);
        display.setCursor(65, 53);
        display.print("HI:");
        display.print(maxAdc);

        display.display();
    }

    // Also available in Arduino Serial Monitor at 115200 baud.
    Serial.print("ADC: ");
    Serial.print(adc);
    Serial.print("  Voltage: ");
    Serial.print(voltage, 3);
    Serial.print(" V  Min: ");
    Serial.print(minAdc);
    Serial.print("  Max: ");
    Serial.println(maxAdc);
    delay(200);
}
