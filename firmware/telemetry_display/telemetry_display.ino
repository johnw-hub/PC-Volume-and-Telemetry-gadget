// RECONSTRUCTED from final transcript and follow-up patches; not verified against the deployed sketch.
#include <Arduino.h>
#include "Adafruit_TinyUSB.h"

// ---------------- PINOUT ----------------
const uint8_t DIGIT_PINS[4] = {0, 1, 2, 3};                // Common Anode (HIGH = ON)
const uint8_t SEG_PINS[8]   = {4, 5, 6, 7, 8, 9, 10, 11};  // Cathodes A..G, DP (LOW = ON)

const uint8_t ENC_CLK  = 12;
const uint8_t ENC_DT   = 13;
const uint8_t ENC_SW   = 14;
const uint8_t MODE_BTN = 15;
const uint8_t LDR_PIN  = 26;

// ---------------- USB HID (Consumer Control) ----------------
uint8_t const desc_hid_report[] = {
 TUD_HID_REPORT_DESC_CONSUMER()
};
Adafruit_USBD_HID usb_hid;

// ---------------- FONT (A B C D E F G DP, 1 = ON) ----------------
uint8_t getFont(char c) {
 switch (c) {
   case ' ': return 0b00000000;
   case '0': case 'O': return 0b11111100;
   case '1': case 'I': return 0b01100000;
   case '2': return 0b11011010;
   case '3': return 0b11110010;
   case '4': return 0b01100110;
   case '5': return 0b10110110;
   case '6': return 0b10111110;
   case '7': return 0b11100000;
   case '8': return 0b11111110;
   case '9': return 0b11110110;
   case 'C': return 0b10011100;
   case 'c': return 0b00011010;
   case 'G': return 0b10111100;
   case 'L': return 0b00011100;
   case 'U': return 0b01111100;
   case 'o': return 0b00111010;
   case 't': return 0b00011110;
   case 'r': return 0b00001010;
   case 'F': return 0b10001110;
   case 'P': return 0b11001110;
   case 'H': return 0b01101110;
   case '-': return 0b00000010;
   default:  return 0b00000000;
 }
}

// ---------------- SHARED STATE (Core 0 -> Core 1) ----------------
volatile uint8_t framePatterns[4] = {0, 0, 0, 0};
volatile uint16_t onTimeUs = 2000;   // Full brightness (2000us slot)
volatile bool screenOn = true;

// ---------------- TELEMETRY STATE (Core 0) ----------------
const int MODE_COUNT = 8;
int mode = 0;
int lastVol = -1, lastMute = -1;

struct Telemetry {
 int V = 0, M = 0, C = 0, G = 0, U = 0, L = 0, R = 0, F = 0, S = 1;
 char T[5] = "0000";
} data;

String serialBuf = "";
unsigned long wakeUntil = 0;

// Encoder / button state
bool lastClk = true, lastSw = true, lastModeBtn = true;
unsigned long lastMbTime = 0;
bool swTurned = false;
int clickCount = 0;
unsigned long lastClickTime = 0;
const unsigned long DOUBLE_CLICK_WINDOW = 350;

// ---------------- QUADRATURE DECODER (4-State) ----------------
// Index: (prevState << 2) | currState, where state = (CLK << 1) | DT
const int8_t TRANSITIONS[16] = {
  0,  1, -1,  0,   // prev 0: 0->1 (+1), 0->2 (-1)
 -1,  0,  0,  1,   // prev 1: 1->0 (-1), 1->3 (+1)
  1,  0,  0, -1,   // prev 2: 2->0 (+1), 2->3 (-1)
  0, -1,  1,  0    // prev 3: 3->1 (-1), 3->2 (+1)
};

uint8_t prevEncState = 0;
int8_t encAccum = 0;
unsigned long lastPollUs = 0;
unsigned long lastDetentMs = 0;

// Acceleration thresholds (matches your original speed controller)
const unsigned long ACCEL_FAST_MS = 40;
const unsigned long ACCEL_MED_MS  = 85;
const unsigned long SW_DEBOUNCE_MS = 30;

// ---------------- HELPERS (Core 0) ----------------
void sendConsumerKey(uint16_t code) {
 if (!usb_hid.ready()) return;
 usb_hid.sendReport16(0, code);
 delay(2);
 usb_hid.sendReport16(0, 0);
}

void setTwoDigit(char* out, int val) {
 if (val >= 100) {
   out[0] = 'H'; out[1] = 'I';
 } else {
   if (val < 0) val = 0;
   out[0] = '0' + (val / 10);
   out[1] = '0' + (val % 10);
 }
}

void updateDisplayBuffer(unsigned long nowMs) {
 char chars[4] = {' ', ' ', ' ', ' '};
 bool dps[4]   = {false, false, false, false};

 if (mode == 0) {
   if (data.M) {
     chars[0] = 'O'; chars[1] = 'F'; chars[2] = 'F'; chars[3] = ' ';
   } else {
     chars[0] = 'U'; chars[1] = 'o';
     setTwoDigit(&chars[2], data.V);
   }
 } else if (mode == 1) {
   chars[0] = 'C'; chars[1] = 't'; setTwoDigit(&chars[2], data.C);
 } else if (mode == 2) {
   chars[0] = 'G'; chars[1] = 't'; setTwoDigit(&chars[2], data.G);
 } else if (mode == 3) {
   chars[0] = 'C'; chars[1] = 'U'; setTwoDigit(&chars[2], data.U);
 } else if (mode == 4) {
   chars[0] = 'G'; chars[1] = 'L'; setTwoDigit(&chars[2], data.L);
 } else if (mode == 5) {
   chars[0] = 'r'; chars[1] = 'U'; setTwoDigit(&chars[2], data.R);
 } else if (mode == 6) {
   chars[0] = 'F'; chars[1] = 'P'; setTwoDigit(&chars[2], data.F);
 } else {
   for (int i = 0; i < 4; i++) chars[i] = data.T[i];
   dps[1] = ((nowMs / 500) % 2) == 0;  // Blinking middle dot
 }

 for (int i = 0; i < 4; i++) {
   uint8_t p = getFont(chars[i]);
   if (dps[i]) p |= 0b00000001;
   framePatterns[i] = p;
 }
}

void parseLine(String line) {
 line.trim();
 int start = 0;
 while (start < (int)line.length()) {
   int comma = line.indexOf(',', start);
   String part = (comma == -1) ? line.substring(start) : line.substring(start, comma);
   int colon = part.indexOf(':');
   if (colon != -1) {
     String k = part.substring(0, colon);
     String v = part.substring(colon + 1);
     if (k == "T") {
       while (v.length() < 4) v = "0" + v;
       v.substring(0, 4).toCharArray(data.T, 5);
     } else if (k == "V") data.V = v.toInt();
     else if (k == "M") data.M = v.toInt();
     else if (k == "C") data.C = v.toInt();
     else if (k == "G") data.G = v.toInt();
     else if (k == "U") data.U = v.toInt();
     else if (k == "L") data.L = v.toInt();
     else if (k == "R") data.R = v.toInt();
     else if (k == "F") data.F = v.toInt();
     else if (k == "S") data.S = v.toInt();
   }
   if (comma == -1) break;
   start = comma + 1;
 }
 if (lastVol != -1 && (data.V != lastVol || data.M != lastMute)) {
   mode = 0;
 }
 lastVol = data.V;
 lastMute = data.M;
}

// ---------------- CORE 0: USB, ENCODER, SERIAL, LDR ----------------
void setup() {
 pinMode(ENC_CLK, INPUT_PULLUP);
 pinMode(ENC_DT, INPUT_PULLUP);
 pinMode(ENC_SW, INPUT_PULLUP);
 pinMode(MODE_BTN, INPUT_PULLUP);
 analogReadResolution(12);  // 0..4095

 usb_hid.setPollInterval(2);
 usb_hid.setReportDescriptor(desc_hid_report, sizeof(desc_hid_report));
 usb_hid.begin();
 Serial.begin(115200);

 lastClk = digitalRead(ENC_CLK);
 prevEncState = (digitalRead(ENC_CLK) << 1) | digitalRead(ENC_DT);
 lastSw = digitalRead(ENC_SW);
 lastModeBtn = digitalRead(MODE_BTN);
}

void loop() {
 unsigned long now = millis();

 // 1. Read incoming serial telemetry
 while (Serial.available()) {
   char c = Serial.read();
   if (c == '\n') {
     if (serialBuf.length() > 0) parseLine(serialBuf);
     serialBuf = "";
   } else {
     serialBuf += c;
   }
 }

 // 2. Mode Button (GP15)
 bool mb = digitalRead(MODE_BTN);
 if (mb != lastModeBtn && (now - lastMbTime) > 50) {
   lastMbTime = now;
   if (!mb) {
     mode = (mode + 1) % MODE_COUNT;
     wakeUntil = now + 5000;
   }
   lastModeBtn = mb;
 }

  // 3. Rotary Encoder Turn (4-state quadrature, ~1 ms poll, 0 ms A/B debounce)
 unsigned long nowUs = micros();
 if (nowUs - lastPollUs >= 1000) {
   lastPollUs = nowUs;
   uint8_t currState = (digitalRead(ENC_CLK) << 1) | digitalRead(ENC_DT);
   if (currState != prevEncState) {
     int8_t delta = TRANSITIONS[(prevEncState << 2) | currState];
     prevEncState = currState;
     encAccum += delta;

     if (encAccum >= 4 || encAccum <= -4) {
       bool cw = (encAccum < 0);  // Direction reversed in later patch
       encAccum = 0;

       unsigned long dt = now - lastDetentMs;
       lastDetentMs = now;

       // Acceleration: 1 step normal, 2 steps <= 85 ms, 3 steps <= 40 ms
       int steps = 1;
       if (dt <= ACCEL_FAST_MS)     steps = 3;
       else if (dt <= ACCEL_MED_MS) steps = 2;

       mode = 0;
       wakeUntil = now + 5000;

       if (!digitalRead(ENC_SW)) {
         swTurned = true;
         Serial.println(cw ? "FINE:+1" : "FINE:-1");
       } else {
         uint16_t key = cw ? HID_USAGE_CONSUMER_VOLUME_INCREMENT
                           : HID_USAGE_CONSUMER_VOLUME_DECREMENT;
         for (int i = 0; i < steps; i++) {
           sendConsumerKey(key);
         }
       }
     }
   }
 }

 // 4. Rotary Encoder Push Button (GP14) with 30 ms debounce
 static unsigned long lastSwTime = 0;
 bool sw = digitalRead(ENC_SW);
 if (sw != lastSw && (now - lastSwTime) > SW_DEBOUNCE_MS) {
   lastSwTime = now;
   if (!sw) {
     swTurned = false;
   } else if (!swTurned) {
     clickCount++;
     lastClickTime = now;
   }
   lastSw = sw;
 }

 if (clickCount > 0 && (now - lastClickTime) > DOUBLE_CLICK_WINDOW) {
   if (clickCount == 1)      sendConsumerKey(HID_USAGE_CONSUMER_MUTE);
   else if (clickCount == 2) sendConsumerKey(HID_USAGE_CONSUMER_PLAY_PAUSE);
   else if (clickCount >= 3) sendConsumerKey(HID_USAGE_CONSUMER_SCAN_NEXT_TRACK);
   clickCount = 0;
 }

 // 5. Update display buffer (auto-dimming disabled, locked to full brightness)
 static unsigned long lastUiUpdate = 0;
 if (now - lastUiUpdate >= 50) {
   lastUiUpdate = now;
   // int ldrVal = analogRead(LDR_PIN);  // 0..4095
   // onTimeUs = constrain(map(ldrVal, 200, 3500, 300, 2000), 300, 2000);
   onTimeUs = 2000;
   screenOn = (data.S != 0) || (now < wakeUntil);
   updateDisplayBuffer(now);
 }
}

// ---------------- CORE 1: DEDICATED DISPLAY DRIVER ----------------
void setup1() {
 for (int i = 0; i < 4; i++) {
   pinMode(DIGIT_PINS[i], OUTPUT);
   digitalWrite(DIGIT_PINS[i], LOW);
 }
 for (int i = 0; i < 8; i++) {
   pinMode(SEG_PINS[i], OUTPUT);
   digitalWrite(SEG_PINS[i], HIGH);
 }
}

void loop1() {
 const uint16_t slotUs = 2000;  // 2 ms per digit = 125 Hz full refresh

 if (!screenOn) {
   for (int d = 0; d < 4; d++) digitalWrite(DIGIT_PINS[d], LOW);
   delayMicroseconds(slotUs);
   return;
 }

 for (int d = 0; d < 4; d++) {
   // 1. All digits OFF before changing segments (prevents ghosting)
   for (int k = 0; k < 4; k++) digitalWrite(DIGIT_PINS[k], LOW);

   // 2. Write segments for digit d (active-low cathodes)
   uint8_t pattern = framePatterns[d];
   for (int s = 0; s < 8; s++) {
     bool bitOn = (pattern >> (7 - s)) & 1;
     digitalWrite(SEG_PINS[s], bitOn ? LOW : HIGH);
   }

   // 3. Turn digit d ON for LDR-scaled duration, then OFF for remainder
   uint16_t on = onTimeUs;
   digitalWrite(DIGIT_PINS[d], HIGH);
   delayMicroseconds(on);
   digitalWrite(DIGIT_PINS[d], LOW);
   if (slotUs > on) {
     delayMicroseconds(slotUs - on);
   }
 }
}
