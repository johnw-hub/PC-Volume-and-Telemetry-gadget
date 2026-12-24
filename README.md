# PC Volume and Telemetry Gadget

A USB desk controller built around a compact RP2040-Zero, a mechanical rotary encoder, and a vintage four-digit LED display. It began as a low-cost substitute for a dedicated volume knob and became a PC telemetry instrument. A second-generation OLED firmware is now available separately; full hardware validation is pending.

## OLED V2 — December 24, 2026

- [V2 setup, exact wiring, test status, and usage](docs/OLED_V2_SETUP.md)
- [OLED V2 Arduino firmware](firmware/telemetry_oled_v2/telemetry_oled_v2.ino)
- [Optional faster Windows V2 telemetry service](windows/telemetry_v2.py)

V1 remains unchanged. The original host script works with the V2 firmware; the new host supports faster polling. See the V2 setup guide for hardware-test limitations.

## Start here

- [Project handoff](docs/PROJECT_HANDOFF.md) — requirements, pinout, electrical/mechanical design, setup, troubleshooting, lessons learned, open issues and next steps.
- [OLED redesign](docs/OLED_REDESIGN.md) — candidate screens, proposed UX, wiring and firmware changes.
- [OLED layout mockups](docs/OLED_MOCKUPS.svg) — ten reconstructed concepts, including the fixed yellow/blue screen regions.
- [Firmware](firmware/telemetry_display/telemetry_display.ino) — reconstructed latest Arduino C++ sketch, including quadrature patch and direction reversal.
- [Windows telemetry](windows/telemetry.py) and [dependencies](windows/requirements.txt) — reconstructed from the final pasted Python script, before the proposed FPS fix.
- [Original CircuitPython prototype](archive/circuitpython_code.py), [USB boot configuration](archive/circuitpython_boot.py) — historical, superseded.
- [Proposed RTSS FPS patch](archive/proposed_rtss_fps.py) — unverified; do not blindly apply.

## Snapshot status — December 21, 2026

The original vintage LED hardware operated successfully: normal and fine volume handling, live Windows volume synchronization, hardware telemetry and clock. The transcript ends during FPS troubleshooting. The owner subsequently confirmed FPS worked at least once with the original code: the original game did not provide FPS data to RTSS, whereas a locally developed game did; enabling the overlay and restarting the Python telemetry service restored a reading. No FPS code patch was applied. The LED display works but has poor ambient-light contrast. Auto-dimming is disabled. At this historical V1 snapshot the OLED concepts were not yet implemented; see the V2 section above for the subsequent work.

This repository is a technical handoff reconstructed from the project discussion, not a byte-for-byte extraction of the deployed device or PC files. Compare the running sketch and script before overwriting them. No firmware was flashed, no hardware tested, and no dependency versions were pinned during this backup. Original conversation exports, personal photographs, shopping screenshots and the separate educational walkthrough remain private; this repository contains the technical details and recreated conceptual artwork rather than the personal source media.
