// Desktop Gadget V2 - RP2040-Zero + 128x64 SSD1306 OLED.
// Original V1 HID controls/protocol retained. Core 0 handles inputs & USB;
// Core 1 owns the OLED, I2C, ambient sensor and rendering.
#include <Arduino.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include <Adafruit_TinyUSB.h>
#include <atomic>
#include <pico/mutex.h>
#include <ctype.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>

// ---------------- PINOUT: desktop_gadget_v2.sch ----------------
constexpr uint8_t OLED_SDA = 0;
constexpr uint8_t OLED_SCL = 1;
constexpr uint8_t BTN_BACK = 2;
constexpr uint8_t BTN_NEXT = 3;
constexpr uint8_t ENC_SW = 4;
constexpr uint8_t ENC_A = 5;
constexpr uint8_t ENC_B = 6;
constexpr uint8_t LDR_PIN = 26; // LDR to 3V3; 47k to GND.

// ---------------- SETTINGS ----------------
constexpr uint8_t OLED_ROTATION = 0; // 2 = upside down, yellow at bottom.
constexpr bool REVERSE_ENCODER = true; // V1 direction convention; flip if needed.
constexpr uint32_t OVERLAY_MS = 5000;
constexpr uint32_t WAKE_MS = 5000;
constexpr uint32_t CLICK_WINDOW_MS = 350;
constexpr uint32_t BUTTON_DEBOUNCE_MS = 30;
constexpr uint32_t ENCODER_POLL_US = 1000;
constexpr uint32_t DISPLAY_PERIOD_MS = 50;
constexpr uint32_t STALE_MS = 4000;
constexpr bool AUTO_DIM = true;
// Measured 47k-divider range; contrast endpoints can be tuned by preference.
constexpr int ADC_DARK = 700;  // Measured with photoresistor covered.
constexpr int ADC_BRIGHT = 3100; // Measured under normal room lighting.
constexpr int CONTRAST_MIN = 1; // Bench-tested minimum; 0 blanks this OLED.
constexpr int CONTRAST_MAX = 255;
constexpr uint8_t HISTORY_SIZE = 60;

// Fixed yellow rows 0..15, observed separation around row 16.
// All body text starts at row 19; rotate layout if screen is mounted inverted.
Adafruit_SSD1306 display(128, 64, &Wire, -1);

enum Page : uint8_t {
    USAGE, TEMPERATURES, GAMING, CLOCK_PAGE, VOLUME_PAGE,
    CPU_USAGE, GPU_USAGE, RAM_USAGE, CPU_TEMP, GPU_TEMP, FPS_PAGE,
    PAGE_COUNT
};

struct Telemetry {
    int volume = -1, mute = -1, cpuTemp = -1, gpuTemp = -1;
    int cpuUsage = -1, gpuUsage = -1, ram = -1, fps = -1;
    int monitor = 1;
    char time[5] = "";
    float frameMs = -1; // Host field FT (measured and smoothed ms).
    int low1 = -1;      // Host field F1 (RTSS-reported 1% low).
};

struct UiState {
    Telemetry data;
    Page page = USAGE;
    bool overlay = false;
    uint32_t overlayAt = 0;
    bool wake = false;
    uint32_t wakeAt = 0;
    bool gotPacket = false;
    uint32_t lastPacket = 0;
    int16_t fpsHistory[HISTORY_SIZE] = {};
    uint8_t historyHead = 0, historyCount = 0;
};

// Explicit declarations prevent Arduino's generated prototypes from
// being placed before the custom types above.
void drawUsage(const Telemetry& d);
void drawTemperature(const Telemetry& d);
void drawGaming(const Telemetry& d);
void drawClock(const Telemetry& d);
void drawVolume(const Telemetry& d);
void drawFps(const UiState& s);
void render(const UiState& s, uint32_t now);

// Core 0 owns current; Core 1 sees only a mutex-protected copy.
UiState current, shared;
mutex_t stateMutex;
std::atomic<bool> stateReady{false};

// ---------------- USB HID ----------------
uint8_t const desc_hid_report[] = { TUD_HID_REPORT_DESC_CONSUMER() };
Adafruit_USBD_HID usb_hid;

// A small nonblocking queue preserves encoder polling during accelerated turns.
constexpr uint8_t HID_QUEUE_SIZE = 32;
uint16_t hidQueue[HID_QUEUE_SIZE];
uint8_t hidRead = 0, hidWrite = 0;
bool hidPressed = false;
uint32_t hidAt = 0;

void queueHid(uint16_t key) {
    uint8_t next = (hidWrite + 1) % HID_QUEUE_SIZE;
    if (next == hidRead || !TinyUSBDevice.mounted()) return;
    hidQueue[hidWrite] = key;
    hidWrite = next;
}

void serviceHid(uint32_t now) {
    if (!TinyUSBDevice.mounted()) {
        hidRead = hidWrite;
        hidPressed = false;
        return;
    }
    if (!usb_hid.ready() || uint32_t(now - hidAt) < 2) return;
    if (hidPressed) {
        if (usb_hid.sendReport16(0, 0)) {
            hidPressed = false;
            hidRead = (hidRead + 1) % HID_QUEUE_SIZE;
            hidAt = now;
        }
    } else if (hidRead != hidWrite) {
        if (usb_hid.sendReport16(0, hidQueue[hidRead])) {
            hidPressed = true;
            hidAt = now;
        }
    }
}

// ---------------- INPUTS ----------------
struct Button {
    uint8_t pin;
    bool raw = HIGH, stable = HIGH;
    uint32_t changedAt = 0;
    explicit Button(uint8_t p) : pin(p) {}
    void begin() {
        pinMode(pin, INPUT_PULLUP);
        raw = stable = digitalRead(pin);
        changedAt = millis();
    }
    // Returns -1 on press, +1 on release, 0 otherwise.
    int update(uint32_t now) {
        bool reading = digitalRead(pin);
        if (reading != raw) {
            raw = reading;
            changedAt = now;
        }
        if (raw != stable && uint32_t(now - changedAt) >= BUTTON_DEBOUNCE_MS) {
            stable = raw;
            return stable == LOW ? -1 : 1;
        }
        return 0;
    }
};

Button backButton(BTN_BACK), nextButton(BTN_NEXT), encoderButton(ENC_SW);
const int8_t TRANSITIONS[16] = {
     0,  1, -1,  0,
    -1,  0,  0,  1,
     1,  0,  0, -1,
     0, -1,  1,  0
};
uint8_t prevEncState = 0;
int8_t encAccum = 0;
uint32_t lastPollUs = 0, lastDetentMs = 0, lastClickMs = 0;
bool haveDetent = false, swTurned = false;
uint8_t clickCount = 0;

void wakeScreen(uint32_t now) {
    current.wake = true;
    current.wakeAt = now;
}

void showVolume(uint32_t now) {
    current.overlay = true;
    current.overlayAt = now;
    wakeScreen(now);
}

void navigate(int direction, uint32_t now) {
    current.overlay = false;
    current.page = static_cast<Page>((int(current.page) + direction + PAGE_COUNT) % PAGE_COUNT);
    wakeScreen(now);
}

void handleButtons(uint32_t now) {
    if (backButton.update(now) == -1) navigate(-1, now);
    if (nextButton.update(now) == -1) navigate(1, now);

    int edge = encoderButton.update(now);
    if (edge == 1) {
        if (!swTurned) {
            if (clickCount < 3) clickCount++;
            lastClickMs = now;
        }
        swTurned = false;
    }
    // A too-short press never becomes a click; clear its held-turn latch
    // only after the raw switch has actually settled high.
    if (encoderButton.raw == HIGH && encoderButton.stable == HIGH &&
        uint32_t(now - encoderButton.changedAt) >= BUTTON_DEBOUNCE_MS)
        swTurned = false;
    if (clickCount && uint32_t(now - lastClickMs) >= CLICK_WINDOW_MS) {
        if (clickCount == 1) {
            queueHid(HID_USAGE_CONSUMER_MUTE);
            showVolume(now);
        } else if (clickCount == 2) queueHid(HID_USAGE_CONSUMER_PLAY_PAUSE);
        else queueHid(HID_USAGE_CONSUMER_SCAN_NEXT_TRACK);
        clickCount = 0;
    }
    if (edge == -1) wakeScreen(now);
}

void handleEncoder(uint32_t now) {
    uint32_t nowUs = micros();
    if (uint32_t(nowUs - lastPollUs) < ENCODER_POLL_US) return;
    lastPollUs = nowUs;
    uint8_t state = (digitalRead(ENC_A) << 1) | digitalRead(ENC_B);
    if (state == prevEncState) return;
    // Invalid two-bit jumps discard a partial detent, avoiding false steps.
    if ((state ^ prevEncState) == 3) encAccum = 0;
    else encAccum += TRANSITIONS[(prevEncState << 2) | state];
    prevEncState = state;
    if (encAccum < 4 && encAccum > -4) return;

    bool cw = REVERSE_ENCODER ? encAccum < 0 : encAccum > 0;
    encAccum = 0;
    uint32_t dt = now - lastDetentMs;
    int steps = 1;
    if (haveDetent) {
        if (dt <= 40) steps = 3;
        else if (dt <= 85) steps = 2;
    }
    haveDetent = true;
    lastDetentMs = now;
    showVolume(now);

    if (digitalRead(ENC_SW) == LOW) {
        swTurned = true;
        clickCount = 0;
        if (Serial) Serial.println(cw ? "FINE:+1" : "FINE:-1");
    } else {
        for (int i = 0; i < steps; i++)
            queueHid(cw ? HID_USAGE_CONSUMER_VOLUME_INCREMENT :
                           HID_USAGE_CONSUMER_VOLUME_DECREMENT);
    }
}

// ---------------- TELEMETRY INPUT ----------------
constexpr size_t LINE_CAPACITY = 256;
char serialLine[LINE_CAPACITY];
size_t serialLen = 0;
bool discardLine = false;

void addFpsSample(int fps) {
    current.fpsHistory[current.historyHead] = constrain(fps, -1, 32767);
    current.historyHead = (current.historyHead + 1) % HISTORY_SIZE;
    if (current.historyCount < HISTORY_SIZE) current.historyCount++;
}

bool parseField(char* key, char* value) {
    Telemetry& d = current.data;
    if (!strcmp(key, "T")) {
        if (strlen(value) != 4) return false;
        for (int i = 0; i < 4; i++) if (!isdigit((unsigned char)value[i])) return false;
        int hh = (value[0]-'0')*10 + value[1]-'0';
        int mm = (value[2]-'0')*10 + value[3]-'0';
        if (hh > 23 || mm > 59) return false;
        memcpy(d.time, value, 5);
        return true;
    }
    char* end;
    if (!strcmp(key, "FT")) {
        float val = strtof(value, &end);
        if (end == value || *end || !(val >= 0 && val <= 10000)) return false;
        d.frameMs = val;
        return true;
    }
    long v = strtol(value, &end, 10);
    if (end == value || *end || v < -1 || v > 32767) return false;
    if (!strcmp(key, "V")) d.volume = v <= 100 ? v : -1;
    else if (!strcmp(key, "M")) d.mute = v <= 1 ? v : -1;
    else if (!strcmp(key, "C")) d.cpuTemp = v;
    else if (!strcmp(key, "G")) d.gpuTemp = v;
    else if (!strcmp(key, "U")) d.cpuUsage = v <= 100 ? v : -1;
    else if (!strcmp(key, "L")) d.gpuUsage = v <= 100 ? v : -1;
    else if (!strcmp(key, "R")) d.ram = v <= 100 ? v : -1;
    else if (!strcmp(key, "F")) {
        d.fps = v;
    } else if (!strcmp(key, "FR")) {
        addFpsSample(v > 0 ? v : -1);
    } else if (!strcmp(key, "S")) {
        if (v != 0 && v != 1) return false;
        d.monitor = v;
    } else if (!strcmp(key, "F1")) d.low1 = v;
    else return false;
    return true;
}

void parseLine(char* line, uint32_t now) {
    int oldV = current.data.volume, oldM = current.data.mute;
    bool valid = false;
    bool gotFps = false, gotRawFps = false;
    char* save = nullptr;
    for (char* field = strtok_r(line, ",", &save); field; field = strtok_r(nullptr, ",", &save)) {
        char* colon = strchr(field, ':');
        if (!colon) continue;
        *colon = 0;
        if (parseField(field, colon + 1)) {
            valid = true;
            if (!strcmp(field, "F")) gotFps = true;
            if (!strcmp(field, "FR")) gotRawFps = true;
        }
    }
    // New hosts send smoothed F and raw FR together. Old hosts only send F.
    if (gotFps && !gotRawFps)
        addFpsSample(current.data.fps > 0 ? current.data.fps : -1);
    if (valid) {
        current.gotPacket = true;
        current.lastPacket = now;
        if ((oldV >= 0 && current.data.volume >= 0 && oldV != current.data.volume) ||
            (oldM >= 0 && current.data.mute >= 0 && oldM != current.data.mute))
            showVolume(now);
    }
}

void readSerial(uint32_t now) {
    // Bound work per pass so a noisy link cannot starve the encoder.
    for (int i = 0; i < 128 && Serial.available(); i++) {
        char c = Serial.read();
        if (c == '\r') continue;
        if (c == '\n') {
            if (!discardLine && serialLen) {
                serialLine[serialLen] = 0;
                parseLine(serialLine, now);
            }
            serialLen = 0;
            discardLine = false;
        } else if (!discardLine) {
            if (serialLen < sizeof(serialLine) - 1) serialLine[serialLen++] = c;
            else discardLine = true;
        }
    }
}

// ---------------- CORE 0: INPUT & USB ----------------
void setup() {
    mutex_init(&stateMutex);
    pinMode(ENC_A, INPUT_PULLUP);
    pinMode(ENC_B, INPUT_PULLUP);
    backButton.begin();
    nextButton.begin();
    encoderButton.begin();
    prevEncState = (digitalRead(ENC_A) << 1) | digitalRead(ENC_B);
    usb_hid.setPollInterval(2);
    usb_hid.setReportDescriptor(desc_hid_report, sizeof(desc_hid_report));
    usb_hid.begin();
    Serial.begin(115200);
    shared = current;
    stateReady.store(true, std::memory_order_release);
}

void loop() {
    uint32_t now = millis();
    handleButtons(now);
    handleEncoder(now);
    serviceHid(now);
    readSerial(now);

    if (current.overlay && uint32_t(now - current.overlayAt) >= OVERLAY_MS)
        current.overlay = false;
    if (current.wake && uint32_t(now - current.wakeAt) >= WAKE_MS)
        current.wake = false;

    static uint32_t lastPublish = 0;
    if (uint32_t(now - lastPublish) >= 20) {
        lastPublish = now;
        mutex_enter_blocking(&stateMutex);
        shared = current;
        mutex_exit(&stateMutex);
    }
}

// ---------------- CORE 1: DISPLAY / GRAPHICS ----------------
// Standard 6x8 Adafruit font. Use no drawing at y=16 (color transition).
// For rotation 2, keep logical layout readable but the physical colors swap.
void textAt(int x, int y, const char* text, uint8_t size = 1);
void textAt(int x, int y, const char* text, uint8_t size) {
    display.setTextSize(size);
    display.setCursor(x, y);
    display.print(text);
}
void centered(int y, const char* text, uint8_t size = 1);
void centered(int y, const char* text, uint8_t size) {
    int w = int(strlen(text)) * 6 * size;
    textAt(max(0, (128 - w) / 2), y, text, size);
}
void rightText(int right, int y, const char* text, uint8_t size = 1);
void rightText(int right, int y, const char* text, uint8_t size) {
    textAt(max(0, right - int(strlen(text))*6*size), y, text, size);
}
void header(const char* name) {
    centered(4, name);
}
void metricText(char* out, size_t n, int val, const char* unit = "");
void metricText(char* out, size_t n, int val, const char* unit) {
    if (val < 0) snprintf(out, n, "--");
    else snprintf(out, n, "%d%s", val, unit);
}
void bar(int x, int y, int w, int h, int value) {
    display.drawRect(x,y,w,h,SSD1306_WHITE);
    if (value >= 0) {
        int fill = (w-2) * constrain(value,0,100) / 100;
        if (fill > 0) display.fillRect(x+1,y+1,fill,h-2,SSD1306_WHITE);
    }
}
void usageRow(const char* label, int value, int y) {
    char buf[8];
    metricText(buf,sizeof(buf),value,"%");
    textAt(2,y,label);
    bar(26,y,66,9,value);
    rightText(127,y,buf);
}
void drawUsage(const Telemetry& d) {
    header("SYSTEM USAGE");
    usageRow("CPU",d.cpuUsage,20);
    usageRow("GPU",d.gpuUsage,34);
    usageRow("RAM",d.ram,48);
}
void drawTemperature(const Telemetry& d) {
    header("TEMPERATURES");
    textAt(23,20,"CPU");
    textAt(88,20,"GPU");
    display.drawFastVLine(63,20,42,SSD1306_WHITE);
    char cpu[10], gpu[10];
    metricText(cpu,sizeof(cpu),d.cpuTemp,"C");
    metricText(gpu,sizeof(gpu),d.gpuTemp,"C");
    int size1 = strlen(cpu) > 5 ? 1 : 2;
    int size2 = strlen(gpu) > 5 ? 1 : 2;
    textAt(max(0, (63-int(strlen(cpu))*6*size1)/2),36,cpu,size1);
    textAt(65+max(0,(63-int(strlen(gpu))*6*size2)/2),36,gpu,size2);
}
void drawGaming(const Telemetry& d) {
    header("GAMING");
    char buf[16];
    metricText(buf,sizeof(buf),d.fps > 0 ? d.fps : -1);
    textAt(3,20,buf,strlen(buf)>3?2:3);
    textAt(3,45,"FPS");
    if (d.frameMs > 0) snprintf(buf,sizeof(buf),"%.1f ms",d.frameMs);
    else if (d.fps > 0) snprintf(buf,sizeof(buf),"~%.1f ms",1000.0f/d.fps);
    else snprintf(buf,sizeof(buf),"-- ms");
    rightText(127,22,buf);
    if (d.low1 > 0) snprintf(buf,sizeof(buf),"1%%: %d",d.low1);
    else snprintf(buf,sizeof(buf),"1%%: --");
    rightText(127,34,buf);
    usageRow("GPU",d.gpuUsage,54);
}
void drawClock(const Telemetry& d) {
    header("CLOCK");
    // The host still sends HHMM in 24-hour format. Convert for display only.
    if (d.time[0]) {
        int hour24 = (d.time[0] - '0') * 10 + (d.time[1] - '0');
        int hour12 = hour24 % 12;
        if (hour12 == 0) hour12 = 12;
        char buf[8];
        snprintf(buf, sizeof(buf), "%d:%.2s", hour12, d.time + 2);
        const char* period = hour24 >= 12 ? "PM" : "AM";
        // Center the time and period together; align their baselines.
        int timeWidth = int(strlen(buf)) * 18;
        int x = (128 - (timeWidth + 6 + 24)) / 2;
        textAt(x, 25, buf, 3);
        textAt(x + timeWidth + 6, 33, period, 2);
    } else {
        centered(25, "--:--", 3);
    }
    char footer[22];
    if (d.volume >= 0) snprintf(footer,sizeof(footer),"VOL %d%%",d.volume);
    else snprintf(footer,sizeof(footer),"VOL --");
    centered(54,footer);
}
void drawVolume(const Telemetry& d) {
    header("VOLUME");
    if (d.mute == 1) centered(27,"MUTED",3);
    else {
        char buf[10];
        metricText(buf,sizeof(buf),d.volume,"%");
        centered(24,buf,3);
    }
    bar(8,54,112,9,d.volume);
}
void drawSingle(const char* name, int value, const char* unit, bool showBar) {
    header(name);
    char buf[12];
    metricText(buf,sizeof(buf),value,unit);
    centered(24,buf,strlen(buf)>6?2:3);
    if (showBar) bar(8,54,112,9,value);
}
void drawFps(const UiState& s) {
    header("FPS HISTORY");
    char buf[12];
    metricText(buf,sizeof(buf),s.data.fps > 0 ? s.data.fps : -1);
    textAt(2,31,buf,strlen(buf)>3?2:3);
    int top = 20, bottom = 61, left = 66, right = 126;
    display.drawRect(left,top,right-left+1,bottom-top+1,SSD1306_WHITE);
    int peak = 60;
    for (uint8_t i=0;i<s.historyCount;i++) {
        int idx=(s.historyHead+HISTORY_SIZE-s.historyCount+i)%HISTORY_SIZE;
        peak=max(peak,int(s.fpsHistory[idx]));
    }
    int prevX=-1,prevY=0;
    for (uint8_t i=0;i<s.historyCount;i++) {
        int idx=(s.historyHead+HISTORY_SIZE-s.historyCount+i)%HISTORY_SIZE;
        int v=s.fpsHistory[idx];
        if(v<0){prevX=-1;continue;}
        int x=right-1-(s.historyCount-1-i)*(right-left-2)/(HISTORY_SIZE-1);
        int y=bottom-1-v*(bottom-top-2)/peak;
        if(prevX>=0) display.drawLine(prevX,prevY,x,y,SSD1306_WHITE);
        else display.drawPixel(x,y,SSD1306_WHITE);
        prevX=x;prevY=y;
    }
}
void render(const UiState& s, uint32_t now) {
    display.clearDisplay();
    display.setTextWrap(false);
    display.setTextColor(SSD1306_WHITE);
    bool fresh=s.gotPacket && uint32_t(now-s.lastPacket)<STALE_MS;
    if (!fresh) {
        header("PC TELEMETRY");
        centered(25,"WAITING",2);
        centered(48,"Connect host service");
    } else {
        Page page = s.overlay ? VOLUME_PAGE : s.page;
        const Telemetry& d=s.data;
        switch(page) {
            case USAGE: drawUsage(d); break;
            case TEMPERATURES: drawTemperature(d); break;
            case GAMING: drawGaming(d); break;
            case CLOCK_PAGE: drawClock(d); break;
            case VOLUME_PAGE: drawVolume(d); break;
            case CPU_USAGE: drawSingle("CPU USAGE",d.cpuUsage,"%",true); break;
            case GPU_USAGE: drawSingle("GPU USAGE",d.gpuUsage,"%",true); break;
            case RAM_USAGE: drawSingle("RAM USAGE",d.ram,"%",true); break;
            case CPU_TEMP: drawSingle("CPU TEMP",d.cpuTemp,"C",false); break;
            case GPU_TEMP: drawSingle("GPU TEMP",d.gpuTemp,"C",false); break;
            case FPS_PAGE: drawFps(s); break;
            default: drawUsage(d); break;
        }
    }
    display.display();
}

bool oledReady=false, displayAwake=true;
int filteredAdc=-1, lastContrast=-1;
uint32_t lastFrame=0,lastBrightness=0;

void setup1() {
    while (!stateReady.load(std::memory_order_acquire)) delay(1);
    analogReadResolution(12);
    Wire.setSDA(OLED_SDA);
    Wire.setSCL(OLED_SCL);
    Wire.begin();
    // Probe both standard addresses; one was already validated on the bench.
    uint8_t address=0;
    Wire.beginTransmission(0x3C);
    if (Wire.endTransmission()==0) address=0x3C;
    else {
        Wire.beginTransmission(0x3D);
        if (Wire.endTransmission()==0) address=0x3D;
    }
    if (!address) return;
    oledReady=display.begin(SSD1306_SWITCHCAPVCC,address,false,false);
    if (!oledReady) return;
    display.setRotation(OLED_ROTATION);
    display.clearDisplay();
    display.setTextColor(SSD1306_WHITE);
    header("PC TELEMETRY");
    centered(27,"STARTING",2);
    display.display();
}

void loop1() {
    if (!oledReady) { delay(100); return; }
    uint32_t now=millis();
    if (uint32_t(now-lastFrame)<DISPLAY_PERIOD_MS) { delay(1); return; }
    lastFrame=now;
    UiState snap;
    mutex_enter_blocking(&stateMutex);
    snap=shared;
    mutex_exit(&stateMutex);

    bool on=snap.data.monitor != 0 || snap.wake;
    if (on != displayAwake) {
        display.ssd1306_command(on ? SSD1306_DISPLAYON : SSD1306_DISPLAYOFF);
        displayAwake=on;
    }
    if (!on) return;

    if (uint32_t(now-lastBrightness)>=200 || lastContrast<0) {
        lastBrightness=now;
        int raw=analogRead(LDR_PIN);
        filteredAdc=filteredAdc<0 ? raw : (filteredAdc*7+raw)/8;
        int contrast=AUTO_DIM ? map(constrain(filteredAdc,ADC_DARK,ADC_BRIGHT),
                                     ADC_DARK,ADC_BRIGHT,CONTRAST_MIN,CONTRAST_MAX)
                              : CONTRAST_MAX;
        if (lastContrast<0 || abs(contrast-lastContrast)>=3) {
            display.ssd1306_command(SSD1306_SETCONTRAST);
            display.ssd1306_command(contrast);
            lastContrast=contrast;
        }
    }
    render(snap,now);
}
