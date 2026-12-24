#include <Arduino.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>

Adafruit_SSD1306 display(128, 64, &Wire, -1);
bool oledReady = false;

void setup() {
    Serial.begin(115200);

    Wire.setSDA(0);
    Wire.setSCL(1);
    Wire.begin();

    uint8_t address = 0x3C;
    Wire.beginTransmission(address);
    if (Wire.endTransmission() != 0) {
        address = 0x3D;
    }

    oledReady = display.begin(
        SSD1306_SWITCHCAPVCC, address, false, false
    );

    if (!oledReady) {
        Serial.println("OLED initialization failed");
        return;
    }

    display.setRotation(0);
    display.setTextColor(SSD1306_WHITE);
    display.setTextWrap(false);
}

void loop() {
    if (!oledReady) {
        delay(1000);
        return;
    }

    const uint8_t levels[] = {255, 5, 0};

    for (uint8_t contrast : levels) {
        display.clearDisplay();

        display.setTextSize(1);
        display.setCursor(31, 4);
        display.print("DIM TEST");

        display.setTextSize(2);
        display.setCursor(0, 25);
        display.print("TEST TEXT");

        display.setTextSize(1);
        display.setCursor(0, 53);
        display.print("Contrast: ");
        display.print(contrast);

        display.display();

        display.ssd1306_command(SSD1306_SETCONTRAST);
        display.ssd1306_command(contrast);

        Serial.print("Contrast: ");
        Serial.println(contrast);

        delay(5000);
    }
}
