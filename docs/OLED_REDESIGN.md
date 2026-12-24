# OLED revision — design concepts, not implemented

> **December 24, 2026 update:** This is the historical concept document. The implemented V2 sketch, actual schematic pin assignments, and test status are in [OLED_V2_SETUP.md](OLED_V2_SETUP.md). Use that guide rather than the proposed pinout below.


The original four-digit vintage LED display is usable but is visually cluttered by unlit segments reflecting ambient light. OLED removes the need for manual direct-drive multiplexing, optical contrast filters and single-segment resistors. It also makes full labels and multiple metrics possible. Preserve the original build as a working historical prototype and consider using a spare RP2040-Zero for this revision.

## Candidate modules seen in original discussion
| Attribute | 0.91 inch wide OLED | 0.96 inch OLED |
|---|---|---|
| Listing | JAMHER monochrome white 128×32 I²C OLED | DORHEA 128×64 SSD1306 I²C yellow/blue |
| Display size | 0.91 inch diagonal | 0.96 inch diagonal |
| Pixels | 128×32 | 128×64 |
| Colors | White on black | Typically top 16 rows yellow, remaining 48 rows blue; fixed physical zones, NOT a programmable multicolor display |
| Interface | I²C, 4 pins (VCC, GND, SDA, SCL) | I²C, 4 pins |
| Supply claimed in listing | 3.3–5 V | 3.3–5 V |
| Listing snapshot, not current price | $7.99 single | $5.99 single, $9.99/4, $12.99/5 |
| Best use | Wide strip, one large metric | Multi-metric dashboard, header plus content |

The exact controller for the 0.91-in board was not independently identified; verify it. Confirm actual module pin order, voltage requirements, I²C pull-ups, address (often 0x3C, sometimes 0x3D) and color split before writing firmware. Use 3.3 V logic-compatible connection; do not rely on listing claims alone. The 0.96-in listing shows four corner mounting holes. No confirmed purchase yet, no module mechanical dimensions beyond marketed display diagonal.

## UX concepts carried forward

[View all ten mockups](OLED_MOCKUPS.svg). The graphics recreate the lost chat concepts; values are illustrative rather than recorded measurements.

### Wide monochrome 128×32
1. Volume: SYSTEM/VOLUME text, large 32% and horizontal bar.
2. Temperatures: CPU 39°C and GPU 51°C side by side.
3. Utilization: three compact CPU, GPU, RAM rows with percentages and bars.
4. Gaming: large FPS and miniature history chart.
5. Clock: HH:MM with optional date.
6. Mute: crossed speaker icon and large MUTED label.

### Yellow/blue 128×64
7. Volume: fixed yellow SYSTEM VOLUME header; blue 32% and full-width progress bar.
8. System status: yellow heading, blue temperature and load indicators, RAM.
9. Performance: yellow heading, large blue FPS and history sparkline.
10. Clock: yellow date header, large blue time, optional CPU temp/volume footer.

Use 128×64 as likely next choice because of vertically larger dashboard. The mockups are conceptual design graphics, not literal generated device bitmaps. Date/time format and graph history are new capabilities, not implemented.

## Preserve existing behaviors
- Rotate: native HID volume and speed-based acceleration, held rotate fine ±1 over serial.
- Encoder button single/double/triple and separate mode button.
- Automatically switch to large volume page when rotation or external volume/mute change is detected.
- Proposed **new** behavior: return to prior/default dashboard 5 seconds after the last volume interaction. Distinguish a screen wake timestamp from a volume-overlay expiry timestamp (unlike current original script).
- Windows monitor-aware screen blanking. Brightness sensor works and can now be useful: map ADC to contrast levels, possibly smooth readings and calibrate minimum/maximum. Preserve LDR and button pin assignments. Consider long-lived static OLED content/blanking.
- Combined system status page instead of requiring users to click individual modes; mode button can cycle dashboard/clock/gaming/volume/etc. No final page count or UI order yet.

## Implementation approach

Avoid needless migration or protocol changes; existing C++ and Arduino tooling stay. Replace display-specific font masks/digit GPIO/scan loop with a rendering layer (e.g. Adafruit SSD1306 and GFX if controller confirmed). These are proposals, not dependency versions verified for the module. Display controller handles physical refresh, so second CPU core is no longer required for scanning; keep rendering separated from encoder timing if I²C writes are blocking. Initial firmware can keep GP12/13/14/15 and LDR GP26, release GP0–11; select confirmed valid hardware I²C pins (candidate GP4 SDA and GP5 SCL for an appropriate RP2040 I²C instance; verify actual board/core mapping before wiring). 4-wire harness and mounting screws instead of soldering eight resistors at display vias. Run I²C test sketch and measure readability before permanent assembly.

The current Windows script and key:value serial protocol can stay untouched for basic OLED upgrade. Current time is HHMM only; add a new optional date field if date desired. FPS has been observed working with the original reader after RTSS overlay activation and telemetry restart. Verify reliable FPS collection before adding history; store sample history on board or host, distinguish no data and zero. Full numeric values including >=100 can now be represented. Retain unknown/unavailable markers rather than misleading zero where host data is invalid.

### Development sequence
1. Preserve operational baseline and source files. Verify actual module controller/pins/supply/address/geometry.
2. Bench-test four-wire OLED on spare board and render a static dashboard. Test brightness and contrast in room lighting.
3. Port drawing functions, labels, bars and glyphs at real resolution; avoid fonts too small to read at desk distance.
4. Reuse tested four-state encoder/HID/serial, then demonstrate end-to-end host volume before adding optional UI features.
5. Implement volume overlay expiry, mode pages, dimming/wake, telemetry histories. Test cold boot, reconnect and monitor sleep.
6. Test enclosure opening, mounting hole centers, connector clearance, viewing angle, button and LDR positioning before printing final. No STEP/STL/Fusion files were supplied for either version.
