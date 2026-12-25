# Desktop gadget V2 — initial build

**Status:** implementation prepared from the owner's schematic and original V1 code. OLED-only test sketch was confirmed working on hardware. Full V2 firmware has passed a desktop C++ mock harness (navigation, volume overlay, serial parsing, drawing bounds, HID/fine commands); the actual Arduino/RP2040 compile and device test are still pending. Optional V2 Python service passed syntax and mocked scheduling/switching tests, not live Windows tests.

## Wiring

| Signal | RP2040-Zero |
|---|---|
| OLED VCC | 3.3 V, verified supply recommendation; do not pull I2C up to 5 V |
| OLED GND | GND |
| SDA | GP0 |
| SCL | GP1 |
| Back button | GP2 |
| Next button | GP3 |
| Encoder push | GP4 |
| Encoder A | GP5 |
| Encoder B | GP6 |
| GL5528 LDR divider | GP26 |

All switches use internal pull-ups, other terminal to ground. LDR to 3V3, 47k resistor to GND, junction to GP26. The original schematic showed 5 V OLED power and unspecified R2; owner corrected the intended resistor to 47k and discussed 3.3 V supply. Confirm final wiring against the physical board. OLED module is the tested 128×64 two-color SSD1306; yellow top, blue bottom, visible gap near row 16. Code keeps headings at row 4 and body below gap. OLED address 0x3C or 0x3D is probed. Drawing rotation defaults to 0; use 2 if physically flipped (colors then swap).

## Install firmware

1. Install Earle Philhower Arduino-Pico core, select RP2040-Zero and **Adafruit TinyUSB** USB stack (as V1).
2. Libraries: Adafruit SSD1306, Adafruit GFX, Adafruit TinyUSB, and dependencies. Use the same Arduino IDE and board config as V1.
3. Open [telemetry_oled_v2.ino](../firmware/telemetry_oled_v2/telemetry_oled_v2.ino) in matching folder. Disconnect the V1 gadget, stop the Windows telemetry service, compile and upload to the spare board.
4. Confirm startup screen / WAITING appears. If blank, check power, SDA/SCL and the already-proven test sketch first.
5. Test native volume in Windows before starting telemetry. If direction reversed, toggle REVERSE_ENCODER; if navigation switches swapped, swap BTN_BACK/BTN_NEXT constants.
6. Start telemetry. Both the existing windows/telemetry.py and new windows/telemetry_v2.py are compatible. Only run one; use a single gadget at first.
7. Test navigation, fast and held turns, click gestures, external volume and mute, monitor sleep/wake and contrast.

## Behavior

- Left/back and right/next cycle pages in both directions with wraparound.
- Pages: System Usage → Temperatures → Gaming → Clock → Volume → CPU Usage → GPU Usage → RAM Usage → CPU Temp → GPU Temp → FPS History.
- Encoder: normal HID native volume, speed acceleration 1/2/3 steps, held fine ±1 via host; single/double/triple click = mute/play-pause/next track.
- Rotation or changed host volume/mute opens volume overlay, extending a five-second timeout. Underlying selected page is retained. Navigation cancels overlay and moves from that underlying page.
- Display normally sleeps with the Windows monitor. User activity wakes it for five seconds. Shared state exchanged safely under short mutex; Core 1 owns display, ADC, render and brightness; Core 0 owns USB and inputs.
- Ambient auto-dimming on by default. Measured ADC range after resistor replacement: approximately 700 covered, 3100 in normal room lighting, and near 4095 with a flashlight. ADC_DARK=700 and ADC_BRIGHT=3100; contrast spans 1–255, saturating at full contrast under normal room lighting or brighter. Owner confirmed contrast 1 gives noticeable auto-dimming; direct testing showed 0 blanks the panel, 5 is dim-ish, and 255 is normal brightness. Set AUTO_DIM=false for fixed maximum contrast. Rotation is configurable in firmware. 
- Sampled FPS history: 60 latest valid/invalid samples (about six seconds with V2 host, 60 seconds with V1). Zero or missing FPS shown as --. The host sends RTSS-reported 1% low when available (v2.13+), not a statistic derived from sparse samples. Gaming page uses an approximate reciprocal of instantaneous FPS (~ms) when actual frame-time field is absent. FT and F1 carry measured frame time and RTSS 1% low when available. FR carries raw history samples; old firmware ignores FR and graphs the smoothed F instead.
- Clock displays 12-hour time with AM/PM, while the host continues sending 24-hour HHMM. Midnight displays 12:00 AM; noon displays 12:00 PM. No date available in original protocol.
- No telemetry for four seconds shows WAITING; normal USB volume still works. Monitor-off flag can blank display until touched.

## Faster host (optional, separate from V1)

[telemetry_v2.py](../windows/telemetry_v2.py) uses SDK-defined RTSS FPS offsets, maps the advertised shared-memory array size, and retains the original audio endpoint refresh and monitor power watcher. The earlier reader used offset 260 instead of 268; V2 correction passed synthetic parser and syntax tests, but live Windows verification is pending. No new dependencies. LibreHardwareMonitor HTTP runs on background thread.

| Data | Target cadence |
|---|---|
| Volume/mute and fine commands | 50 ms |
| FPS | 100 ms |
| CPU/GPU utilization | 250 ms |
| CPU/GPU temperature, RAM, clock, monitor power | 1 s |

These are polling targets, not guaranteed measurement rates; RTSS/LHM may update slower. Faster polling cannot capture every frame time. V2 reads the latest per-frame RTSS timing field (microseconds) at 10 Hz, derives instantaneous FPS and sends measured FT in milliseconds. It falls back to the one-second FPS average when frame timing is unavailable. It does not collect every frame or calculate 1% lows locally. The reported 1% low field is read from the RTSS SDK v2.13+ layout; tenths-of-FPS scaling is provisional pending comparison against the live OSD. `--fps-test` prints both converted and raw low values. Numeric FPS and frame time use a five-sample sliding mean published every 400 ms; raw FPS history continues at 10 Hz with updated firmware. Older firmware still displays the smoothed values and 1% low without reflashing. Use `py telemetry_v2.py --fps-test` to see RTSS readings without the gadget. Press Ctrl+C to exit. The diagnostic displays sampled FPS, one-second average FPS and frame time side by side. The host polls the latest frame timing at 10 Hz, not every rendered frame; actual update speed depends on RTSS.

Close old telemetry first. From Windows PowerShell, run:

```powershell
py telemetry_v2.py
```

If both boards are connected specify the desired port (example only):
```powershell
py telemetry_v2.py --port COM6
```
Default auto-discovery selects first matching TinyUSB device. Do not start two host scripts on the same COM port. To start silently at logon after verification, point your existing Task Scheduler action to the new filename (or rename the new script after backing up the original).
