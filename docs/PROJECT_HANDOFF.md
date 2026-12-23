# Project handoff: PC volume and telemetry gadget

**Snapshot:** 2026-12-21. Original RP2040 LED prototype built and working; OLED revision only contemplated. The source files are transcript reconstructions, not a device readback.

## 1. Design brief and decisions

The original problem: PC speakers have their physical volume adjustment on the subwoofer, and a mechanical keyboard has no dedicated media keys. Retail USB volume controls seemed disproportionately expensive for a device that sends simple consumer HID commands. Build with parts already in stock and inexpensive RP2040 boards, then use a spare vintage display for actual Windows volume feedback. An original Raspberry Pi Zero was considered, but a microcontroller was preferable to booting Linux and configuring USB gadget mode for this task.

The project expanded from two digits to a vintage four-digit display, a separate mode button, telemetry, media shortcuts and ambient light sensing. Six RP2040-Zero-style boards were purchased for about $3 out of pocket after rewards; five remained available at that time. A pair of MAN74A displays was another candidate; the NSB 5882 was selected because it offers four digit positions in a single module.

### User experience (original version)
- Turn normally: native consumer-control HID volume up/down. Windows generally changed volume in 2-percentage-point steps on this PC. Fast rotation emits multiple reports per complete detent.
- Hold encoder shaft while turning: one-percentage-point precision adjustment through bidirectional USB serial and Windows Core Audio; release after turning should not trigger a click.
- Single click: mute toggle. Double click: play/pause. Triple or more: next track. Wait 350 ms after last release to classify the gesture.
- Dedicated mode button: eight display pages; wraps to first.
- Rotary movement or a changed Windows volume/mute value returns the original display to volume mode. **No automatic return to the preceding telemetry mode in the current sketch.** Five-second wake deadline is for temporary display wake when the monitor is off, not page return.
- Blank the gadget when the PC display powers off; button/rotation wakes it temporarily.
- Native normal volume controls should remain functional even with Python stopped. Display data and fine adjustment depend on the Windows service.

| Mode | LED label | Telemetry source |
|---|---|---|
| 0 | Uo32, OFF when muted | Windows master volume and mute |
| 1 | Ct39 | CPU temperature °C |
| 2 | Gt51 | GPU temperature °C |
| 3 | CU34 | CPU use % |
| 4 | GL69 | GPU use % |
| 5 | rU56 | Physical RAM use % |
| 6 | FP99 | FPS (observed working after RTSS/telemetry restart) |
| 7 | HH.MM | 24-hour local PC time; blinking middle DP |

Values are illustrative. Numeric fields use a two-digit formatter: negative values clamp to zero; every value >=100 shows HI (including FPS and temperature, not just percent). Midnight is correctly 0000. The original display cannot show a proper V or full labels; Uo is the seven-segment approximation. OLED can eliminate those compromises.

## 2. Hardware as assembled

| Item | Specification / observation |
|---|---|
| MCU | RP2040-Zero form factor, USB-C; dual Cortex-M0+ cores, 3.3 V GPIO; Arduino board setting Waveshare RP2040 Zero or compatible |
| Display | National Semiconductor NSB 5882, four red digits, common anode; shared segments A–G + DP; 16-pin edge, double-sided PCB, existing translucent red face |
| Encoder | Bare mechanical quadrature A/B with integrated push shaft; middle terminal of three rotational pins is common/GND; separate two switch terminals |
| Mode button | Dedicated momentary switch, active low |
| Ambient sensor | Photoresistor (LDR, not a photodiode), ADC0 GP26, 10 kΩ divider resistor |
| Segment resistors | 8 individual resistors; originally 330 Ω, changed to 100 Ω in assembled prototype to address brightness |
| Wiring | 28 AWG wire to display vias and board pads; hot glue for strain relief |
| Enclosure | Custom printed compact desk enclosure designed in CAD; recessed display, metal-faced knob lower left, round mode button lower right, exposed LDR above display, USB cable exits rear |
| Misc. stock | Second unused vintage module and period driver ICs stored alongside display; driver part numbers unknown. PCB marking reported as KS294VO/KS294V0; exact manufacturer/date not established. |

No exact enclosure CAD file, driver part numbers, measured electrical current or display datasheet is present in this snapshot.

### Verified-by-user display pin observations / final wiring

Common-anode selection is active HIGH; segment cathodes are active LOW. Pins are display pad numbers, not RP2040 physical pad indices.

| Signal | NSB 5882 pad | RP2040 GPIO | Wiring |
|---|---:|---:|---|
| Digit 1 (left) | 4 | 0 | common anode |
| Digit 2 | 7 | 1 | common anode |
| Digit 3 | 10 | 2 | common anode |
| Digit 4 (right) | 14 | 3 | common anode |
| A top | 1 | 4 | segment resistor in series |
| B upper right | 11 | 5 | segment resistor in series |
| C lower right | 8 | 6 | segment resistor in series |
| D bottom | 3 | 7 | segment resistor in series |
| E lower left | 13 | 8 | segment resistor in series |
| F upper left | 12 | 9 | segment resistor in series |
| G middle | 16 | 10 | segment resistor in series |
| DP | 15 | 11 | segment resistor in series |
| Encoder A/CLK | — | 12 | INPUT_PULLUP, switch to GND |
| Encoder B/DT | — | 13 | INPUT_PULLUP, switch to GND |
| Encoder push | — | 14 | INPUT_PULLUP, switch to GND |
| Mode push | — | 15 | INPUT_PULLUP, switch to GND |
| LDR divider | — | 26 | ADC0 |

Display pads 2, 5, 6, 9: unused in working 7-segment mapping, left floating. Other possible central vertical segments were not successfully mapped and are not driven.

LDR: 3V3 → LDR → junction at GP26 → 10 kΩ → GND. Encoder rotation common and push-switch common go to GND. LDR resistance drops in brighter light so divider output tends to rise. Firmware requests 12-bit ADC (0–4095). Auto-dim map (ADC 200–3500 → 300–2000 µs, clamped) remains commented out; fixed 2000 µs on-time active.

### Electrical review before recreating
The as-built pinout is recorded as history, not a verified electrical reference design. Direct GPIO common-anode drive is particularly important to review: the selected digit pin sources the sum of illuminated segment currents, not just a single LED. Lower 100 Ω resistors improved brightness, but combined peak current, per-pin and bank limits, LED characteristics and the actual GPIO voltage under load have not been measured/verified. Do not assume a 25% duty cycle removes peak current constraints. Prefer a properly designed driver stage after checking datasheets. Existing driver IC part numbers should be identified before selecting a compatible approach (a BCD-only decoder limits arbitrary glyphs). Bench-test brightness, current and contrast before using permanent solder/glue. No 5 V should be applied directly to an RP2040 GPIO.

The current display is usable but ambient illumination makes unlit segments as visible as when powered off. This observation rules out electrical ghosting as the principal visual problem. Red Sharpie was tried; it helped somewhat. A temporary transparent red gel or taillight repair film is a proposed contrast test; additional filtering also reduces emitted light. The vintage face already has red tint. No permanent filter confirmed.

## 3. Software and architecture

One USB cable provides power and a composite link:
- HID consumer-control reports: ordinary volume, mute, playback and next track, independent of host script.
- USB CDC serial: actual volume and telemetry flow from host to gadget; fine adjustment commands go back to host.
- After transition to Arduino TinyUSB, VID:PID string 239A:CAFE was observed; COM6 was the active port in testing. Discovery matches hardware ID instead of hardcoding COM6. Other boards using the same identifier could match; no serial-number USB selection implemented.

Core 0: setup() and loop() initialize inputs, USB HID and CDC; read lines, parse fields, detect mode button, decode A/B states, send media commands, evaluate click gestures, schedule logical display refresh and screen wake; publish masks via shared framePatterns[4], onTimeUs and screenOn.
Core 1: setup1() and loop1() independently scan LEDs. All digits off before switching segment outputs; bit 7 = A through bit 0 = DP, 1 means illuminated; output LOW for lit cathode; select one anode HIGH, wait on-time, disable anode, blank remainder. Four 2 ms slots = 8 ms nominal frame, roughly 125 Hz before overhead, 25% maximum duty per digit. Logical frame refresh 50 ms; PC reports about once per second. This replaces single-loop CircuitPython that flashed/flickered during serial and encoder work.

### Encoder
The robust solution was adapted from a previous speed controller: use valid two-bit state transitions, not independent time debouncing of A/B. State = (A << 1) | B, index = (previous << 2) | current. Table:
```
 0,  1, -1,  0
-1,  0,  0,  1
 1,  0,  0, -1
 0, -1,  1,  0
```
A complete state cycle accumulates ±4; opposite bounce cancels. Sample scheduled at 1 ms, no time debounce for A/B. Direction corrected with cw = (encAccum < 0). Acceleration based on time since previous recognized detent: <=40 ms three native key steps; <=85 ms two; otherwise one. Fine held turn always sends only one ±1 command. Push switch accepted state edges separated by >30 ms; mode switch >50 ms. Click decision 350 ms. Wake extension 5000 ms.

### Serial protocol
Newline-delimited ASCII/UTF-8 fields, nominal baud 115200. No handshake/version or checksum. Example (illustrative):
```
V:32,M:0,C:39,G:51,U:34,L:69,R:56,F:144,T:0000,S:1
```
V master volume 0–100; M mute 0/1; C and G CPU/GPU temperatures °C; U and L CPU/GPU usage %; R RAM usage %; F FPS; T wall time HHMM (leading zeros retained); S Windows display power flag. Trailing newline required. No date field. Firmware ignores unknown keys and handles each key separately. Reverse commands: FINE:+1 and FINE:-1 with newline. Python reads current scalar and changes by ±0.01 clamped [0,1].

### Host data sources
- Windows 11 desktop, Ryzen 5 5600X and Radeon RX 6900 XT as reported in original project.
- Pycaw/comtypes: Windows audio endpoint (new EndpointVolume property, older COM Activate fallback). Updated to resolve the current default playback endpoint on every telemetry cycle; transient lookup/read failures retry on the next cycle.
- LibreHardwareMonitor local JSON: http://localhost:8085/data.json, request timeout 0.5 seconds. Recursively parse nested Children; SensorId and Text used to identify CPU/GPU temp/load; CPU temp maximum matching package/core/Tctl, GPU core match, CPU total. psutil supplies RAM percent and fallback CPU percent.
- RTSS: current Python implementation reads named shared memory RTSSSharedMemoryV2 via mmap/struct, not the web endpoint. The transcript ends with FPS troubleshooting, but the owner subsequently confirmed that the original game did not provide FPS data to RTSS. A locally developed game did; enabling the overlay and restarting the telemetry service produced a reading with unchanged code. No code changes were made. The proposed patch is retained solely as historical, untested material; no need to apply it to a working setup.
- Monitor state: hidden Windows message window on background daemon thread using ctypes; GUID_CONSOLE_DISPLAY_STATE with WM_POWERBROADCAST/PBT_POWERSETTINGCHANGE. Stores global monitor_on flag; zero when off, one otherwise.
- datetime.now().strftime("%H%M") supplies local time.
- Main loop reconnects if missing serial, reads queued fine-adjust commands, collects metrics, writes packet, sleeps 1 second.

## 4. Setup and operating notes

### Arduino firmware
1. Install Arduino IDE. Historical configuration: Earle F. Philhower RP2040 board package (the log showed core 6.5.0; not a pinned requirement). Additional Boards Manager URL: https://github.com/earlephilhower/arduino-pico/releases/download/global/package_rp2040_index.json
2. Select Waveshare RP2040 Zero (or actual compatible board) and Adafruit TinyUSB USB stack. Install Adafruit TinyUSB library; duplicate bundled/installed libraries were observed in prior compile output.
3. Open firmware/telemetry_display/telemetry_display.ino in its matching folder. Compare to original deployed sketch before upload. Save: prior Arduino IDE unsaved temp sketch unexpectedly reset to empty setup/loop; use a named permanent sketch directory.
4. Close Python telemetry and Arduino Serial Monitor before opening/flashing the port. Select enumerated port. If automatic reset fails, hold BOOT while reconnecting USB and use RPI-RP2 bootloader / upload as appropriate.
5. Compile before flashing; the earlier HID constant HID_USAGE_CONSUMER_SCAN_NEXT was rejected, corrected to HID_USAGE_CONSUMER_SCAN_NEXT_TRACK.
6. Confirm native volume and mute before running host telemetry.

### Windows host
1. Install Python 3; if python command not present on PATH use the Windows py launcher. Install dependencies:
```powershell
py -m pip install -r windows/requirements.txt
```
2. Run LibreHardwareMonitor; enable Options → Remote Web Server → Run at port 8085. Verify http://localhost:8085/data.json returns sensor data. Keep locally scoped rather than intentionally exposing telemetry over network.
3. Install/start RivaTuner Statistics Server if FPS is wanted. Test overlay in an actual game to confirm RTSS capture, then restart the Python telemetry service if FPS is not updating. This restored FPS with the original script at least once. Test with console output before running silently.
4. Run `py windows/telemetry.py` using repo-relative paths. Expect a connection message naming COM port. Stop the process before reflashing; do not run two serial consumers at once.
5. Silent logon: find pythonw path with `py -c "import sys; print(sys.executable.replace('python.exe','pythonw.exe'))"`. Task Scheduler → Create Task, run only when user logged on, at logon with optional 10-sec delay. Action start chosen pythonw.exe with full absolute telemetry.py path, working directory containing script. Disable maximum run duration and optionally restart on failure. This was the recommended setup, not confirmed installed. Startup-folder shortcut to pythonw plus script path is simpler.
6. Verify volume changes externally and with knob, mode cycling, mute, fine turn, double/triple, monitor timeout/wake, clock, temperatures/load and reconnect.

## 5. Troubleshooting history

| Symptom | Outcome / takeaway |
|---|---|
| First encoder always moved volume down | One channel appeared stuck electrically; continuity test and disconnect isolated solder bridge directly at encoder. User cleared it. Check actual A/B transitions before rewriting decoder. |
| Initial firmware used CircuitPython | boot.py enables separate console and data serial; Adafruit HID module copied into lib. UI flicker persisted with serial, string formatting and encoder interaction. Prototype archived for comparison. |
| Display dim after assembly | 330 Ω was the conservative initial choice, but vintage LEDs and multiplex duty made it dim. Higher current via 100 Ω helped; a display was damaged during work through hot glue, then a working unit was assembled. Future design needs bench test and proper driver analysis first. |
| Dimming never desirable | LDR does work; firmware dimmed already-dim display, so lock 2000 µs and leave wiring in place; re-enable only after achieving enough brightness headroom. |
| Volume stopped after code rewrite | Normal volume was changed from HID to serial without a matching Windows command handler. User preferred original 2% HID behavior; restored. Keep interface changes aligned. |
| Flicker when turning | User proposed independent Core 1 display refresh; moved to Arduino C++, Core 0 logic/Core 1 scan. Substantial improvement. |
| Arduino compilation | Next-track constant corrected; see setup. |
| Telemetry absent after C++ migration | Previous Python detection looked for CircuitPython VID/description and data interface; changed to observed TinyUSB 239A:CAFE. |
| 76 ↔ 78 bouncy volume | 3/10 ms edge debounce attempts unreliable; brought in four-state transition table. Direction was flipped, fixed with <0. |
| FPS initially absent | The original game did not provide FPS data to RTSS; a different, locally developed game did. Enabling its overlay and restarting Python telemetry produced a reading with unchanged code. Historical proposed shared-memory patch was never applied. If it recurs, check startup order and diagnostics before modifying the reader. |
| Audio output switched from HDMI to Realtek | Native HID followed the new output; telemetry stayed on the original endpoint. Fixed by re-resolving the default playback endpoint each cycle and retrying transient errors. Mocked switch/recovery test passed; physical validation pending. |
| 00:00 seemed like failed telemetry | Midnight; working clock. |
| Inactive LEDs visible | Same when unplugged, ambient reflection rather than software ghosting; filter trial planned. |

## 6. Maintenance and open work

- Obtain actual running .ino and telemetry.py to replace/confirm reconstructions. Preserve baseline before changing firmware.
- FPS was observed working with unchanged code after restart. If it recurs, first test a game known to expose FPS to RTSS, then investigate startup order and error handling; verify shared-memory schema before making any reader changes. The reader picks max and returns zero on exceptions. The archived patch is untested and unnecessary for the observed recovery.
- Ensure reliable PC serial reconnection/error handling, including explicit close and try again; distinguish missing sensor readings from zero; default audio endpoint now refreshes on every cycle (implemented; Windows hardware validation pending).
- Shared volatile variables are not a full inter-core synchronization strategy. If improving vintage firmware, use proper atomic/lock/frame handoff; ensure encoder poll cannot starve due to HID delay or serial.
- 50 ms GUI update, approx 1 sec host telemetry means displayed volume can lag; held fine adjustment processed during host polling. Improve independently if desired.
- Consider a proper display driver. Identify spare IC markings from garage; verify electrical limits.
- OLED v2: see separate design brief and visual gallery. Build as second unit if practical (remaining boards), leave working first build intact.
- Avoid storing sensitive personal screenshots/chat data in this public repository. Educational code walkthrough exists separately; original transcript is the historical source.

## 7. Handoff principles for future assistant sessions
Maintain a single source of truth and keep track of all interconnected code. Never frame a mismatch introduced by a code change as the user's forgotten task. Provide exact files and locations, explain concepts in context, test incremental changes, protect working baseline, and label guesses vs measured facts. User learns best from practical application and wants to understand code rather than just paste opaque changes.
