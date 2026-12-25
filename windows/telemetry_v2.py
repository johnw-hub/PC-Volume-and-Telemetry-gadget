# V2 host: faster independent telemetry intervals; V1 protocol and audio fix retained.
import time
from collections import deque
import struct
import ctypes
import ctypes.wintypes as wt
import threading
from datetime import datetime

import requests
import psutil
import serial
import serial.tools.list_ports
from comtypes import CLSCTX_ALL
from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

# ---------------- CONFIG ----------------
LHM_URL = "http://localhost:8085/data.json"
BAUD = 115200
POLL_INTERVAL = 1.0
# RTSS statistics framerate fields typically use tenths of FPS.
# Verify against the live OSD using --fps-test (raw value is also printed).
RTSS_LOW_DIVISOR = 10.0

# ---------------- MONITOR POWER STATE ----------------
monitor_on = 1

def start_display_power_watcher():
   global monitor_on

   class GUID(ctypes.Structure):
       _fields_ = [
           ("Data1", wt.DWORD), ("Data2", wt.WORD),
           ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8),
       ]

   # GUID_CONSOLE_DISPLAY_STATE {6fe69556-704a-47a0-8f24-c28d936fda47}
   GUID_CONSOLE_DISPLAY_STATE = GUID(
       0x6FE69556, 0x704A, 0x47A0,
       (ctypes.c_ubyte * 8)(0x8F, 0x24, 0xC2, 0x8D, 0x93, 0x6F, 0xDA, 0x47)
   )

   class POWERBROADCAST_SETTING(ctypes.Structure):
       _fields_ = [
           ("PowerSetting", GUID),
           ("DataLength", wt.DWORD),
           ("Data", wt.DWORD),
       ]

   WM_POWERBROADCAST = 0x0218
   PBT_POWERSETTINGCHANGE = 0x8013
   WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_longlong, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

   # Tell ctypes the exact 64-bit argument/return types for DefWindowProcW
   user32 = ctypes.windll.user32
   user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
   user32.DefWindowProcW.restype = ctypes.c_longlong

   def wnd_proc(hwnd, msg, wparam, lparam):
       global monitor_on
       if msg == WM_POWERBROADCAST and wparam == PBT_POWERSETTINGCHANGE:
           pbs = ctypes.cast(lparam, ctypes.POINTER(POWERBROADCAST_SETTING)).contents
           monitor_on = 0 if pbs.Data == 0 else 1
       return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

   def worker():
       class WNDCLASSW(ctypes.Structure):
           _fields_ = [
               ("style", wt.UINT), ("lpfnWndProc", WNDPROC),
               ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
               ("hInstance", wt.HINSTANCE), ("hIcon", wt.HICON),
               ("hCursor", wt.HANDLE), ("hbrBackground", wt.HBRUSH),
               ("lpszMenuName", wt.LPCWSTR), ("lpszClassName", wt.LPCWSTR),
           ]
       proc = WNDPROC(wnd_proc)
       wc = WNDCLASSW()
       wc.lpfnWndProc = proc
       wc.hInstance = ctypes.windll.kernel32.GetModuleHandleW(None)
       wc.lpszClassName = "TelemetryPowerWatcher"
       user32.RegisterClassW(ctypes.byref(wc))
       hwnd = user32.CreateWindowExW(
           0, wc.lpszClassName, "", 0, 0, 0, 0, 0, None, None, wc.hInstance, None
       )
       user32.RegisterPowerSettingNotification(
           hwnd, ctypes.byref(GUID_CONSOLE_DISPLAY_STATE), 0
       )
       msg = wt.MSG()
       while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
           user32.TranslateMessage(ctypes.byref(msg))
           user32.DispatchMessageW(ctypes.byref(msg))

   threading.Thread(target=worker, daemon=True).start()

# ---------------- HARDWARE TELEMETRY ----------------
def get_volume_interface():
   devices = AudioUtilities.GetSpeakers()
   if hasattr(devices, "EndpointVolume"):
       return devices.EndpointVolume
   iface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
   return ctypes.cast(iface, ctypes.POINTER(IAudioEndpointVolume))

def parse_lhm_node(node, out):
   text = node.get("Text", "")
   val = node.get("Value", "")
   nid = node.get("SensorId", "").lower()
   if val and val != "-":
       try:
           num = float(val.split()[0].replace(",", ""))
           if "temperature" in nid:
               if "cpu" in nid and ("tctl" in text.lower() or "package" in text.lower() or "core" in text.lower()):
                   out["cpu_t"] = max(out["cpu_t"], int(round(num)))
               elif "gpu" in nid and "core" in text.lower():
                   out["gpu_t"] = int(round(num))
           elif "load" in nid:
               if "cpu" in nid and "total" in text.lower():
                   out["cpu_u"] = int(round(num))
               elif "gpu" in nid and "core" in text.lower():
                   out["gpu_u"] = int(round(num))
       except Exception:
           pass
   for child in node.get("Children", []):
       parse_lhm_node(child, out)

def get_lhm_stats():
   out = {"cpu_t": 0, "gpu_t": 0, "cpu_u": int(psutil.cpu_percent()), "gpu_u": 0}
   try:
       r = requests.get(LHM_URL, timeout=0.5)
       parse_lhm_node(r.json(), out)
   except Exception:
       pass
   return out

# RTSS V2 header: signature, version, app stride, app array offset, slot count.
# Application entry prefix: PID (4), name (260), flags (4),
# followed by dwTime0, dwTime1 and dwFrames at offsets 268/272/276.
# Source: RTSS SDK RTSSSharedMemory.h, RTSS_SHARED_MEMORY_APP_ENTRY.
def rtss_layout(buf):
    sig, ver, stride, offset, count = struct.unpack_from("<IIIII", buf, 0)
    if sig != 0x52545353 or ver >> 16 != 2:
        raise ValueError("RTSS V2 shared memory is not initialized")
    size = offset + count * stride
    if stride < 280 or offset < 20 or count > 4096 or size > 512 * 1024 * 1024:
        raise ValueError("Invalid RTSS application array layout")
    return stride, offset, count, size

def parse_rtss_stats(buf):
    stride, offset, count, size = rtss_layout(buf)
    if size > len(buf):
        raise ValueError("Incomplete RTSS shared memory view")
    best = (0, 0, 0.0, -1, 0)  # FPS, 1s avg, ms, 1% low, raw low statistic
    version = struct.unpack_from("<I", buf, 4)[0]
    best_score = 0
    for i in range(count):
        base = offset + i * stride
        pid, = struct.unpack_from("<I", buf, base)
        if not pid:
            continue
        t0, t1, frames = struct.unpack_from("<III", buf, base + 268)
        elapsed = (t1 - t0) & 0xffffffff
        avg = 0
        if t0 and 0 < elapsed <= 60000 and frames:
            avg = int(round(1000.0 * frames / elapsed))
            if not 0 < avg <= 32767:
                avg = 0
        # RTSS SDK: dwFrameTime in microseconds, updated once per frame.
        frame_us = struct.unpack_from("<I", buf, base + 280)[0] if stride >= 284 else 0
        instant = int(round(1000000.0 / frame_us)) if frame_us else 0
        if not 0 < instant <= 32767:
            instant = 0
        fps = instant or avg
        # Keep both measurements from the same application; preserve the
        # original highest-average-FPS selection if multiple apps are present.
        score = avg or instant
        if score > best_score:
            best_score = score
            # RTSS SDK v2.13+ statistic, after the aligned LARGE_INTEGER
            # timestamps and 1024-element low-frametime buffer.
            low_raw = struct.unpack_from("<I", buf, base + 9176)[0] if version >= 0x0002000D and stride >= 9180 else 0
            low = int(round(low_raw / RTSS_LOW_DIVISOR)) if low_raw else -1
            if not 0 < low <= 32767:
                low = -1
            best = (fps, avg, frame_us / 1000.0 if instant else 0.0, low, low_raw)
    return best

def get_rtss_stats(debug=False):
    # Open the existing mapping only (never create a new RTSS mapping).
    k32 = ctypes.windll.kernel32
    k32.OpenFileMappingW.argtypes = [wt.DWORD, wt.BOOL, wt.LPCWSTR]
    k32.OpenFileMappingW.restype = wt.HANDLE
    k32.MapViewOfFile.argtypes = [wt.HANDLE, wt.DWORD, wt.DWORD, wt.DWORD, ctypes.c_size_t]
    k32.MapViewOfFile.restype = ctypes.c_void_p
    k32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
    k32.UnmapViewOfFile.restype = wt.BOOL
    k32.CloseHandle.argtypes = [wt.HANDLE]
    k32.CloseHandle.restype = wt.BOOL
    handle = None
    view = None
    try:
        FILE_MAP_READ = 0x0004
        handle = k32.OpenFileMappingW(FILE_MAP_READ, False, "RTSSSharedMemoryV2")
        if not handle:
            raise OSError("RTSS shared mapping not found or inaccessible")
        view = k32.MapViewOfFile(handle, FILE_MAP_READ, 0, 0, 20)
        if not view:
            raise OSError("Could not map RTSS header")
        stride, offset, count, size = rtss_layout(ctypes.string_at(view, 20))
        k32.UnmapViewOfFile(view)
        view = None
        # Map the advertised length, not a fixed 64 KiB.
        view = k32.MapViewOfFile(handle, FILE_MAP_READ, 0, 0, size)
        if not view:
            raise OSError("Could not map complete RTSS application array")
        # ctypes exposes the mapped region without copying the entire array.
        buf = (ctypes.c_ubyte * size).from_address(view)
        fps, avg, frame_ms, low, low_raw = parse_rtss_stats(buf)
        if debug:
            print(f"RTSS: FPS {fps or 'unavailable'} | 1s avg {avg or '--'} | frame time {frame_ms:.3f} ms | 1% low {low if low > 0 else '--'} (raw {low_raw})", flush=True)
        return fps, avg, frame_ms, low, low_raw
    except (OSError, ValueError, struct.error) as exc:
        if debug:
            print(f"RTSS: {exc}", flush=True)
        return 0, 0, 0.0, -1, 0
    finally:
        if view:
            k32.UnmapViewOfFile(view)
        if handle:
            k32.CloseHandle(handle)

def find_rp2040_port():
   for p in serial.tools.list_ports.comports():
       hwid = (p.hwid or "").upper()
       if "239A:CAFE" in hwid:
           return p.device
   return None

# ---------------- V2 SCHEDULER ----------------
# One USB writer; LHM HTTP polls on a background worker so a slow local
# web server does not stall fast FPS/volume messages.
import argparse

FPS_PERIOD = 0.100
FPS_DISPLAY_PERIOD = 0.400
FPS_SMOOTH_SAMPLES = 5
AUDIO_PERIOD = 0.050
USAGE_PERIOD = 0.250
SLOW_PERIOD = 1.000

class FpsReadout:
    def __init__(self):
        self.samples = deque(maxlen=FPS_SMOOTH_SAMPLES)
        self.next_update = 0.0
        self.value = (-1, 0.0)

    def update(self, now, fps, frame_ms):
        if fps <= 0:
            self.samples.clear()
            self.next_update = 0.0
            self.value = (-1, 0.0)
            return self.value
        self.samples.append((fps, frame_ms))
        if now >= self.next_update:
            self.next_update = now + FPS_DISPLAY_PERIOD
            # Mean of sampled FPS and measured frame times. Keep the
            # high-resolution instantaneous samples separately for the graph.
            mean_fps = int(round(sum(f for f, _ in self.samples) / len(self.samples)))
            times = [ms for _, ms in self.samples if ms > 0]
            mean_ms = sum(times) / len(times) if times else 0.0
            self.value = (mean_fps, mean_ms)
        return self.value

def write_fields(ser, **fields):
    packet = ",".join(f"{k}:{v}" for k, v in fields.items()) + "\n"
    ser.write(packet.encode("utf-8"))

class HardwareWorker:
    def __init__(self):
        self.lock = threading.Lock()
        self.latest = {"cpu_t": -1, "gpu_t": -1, "cpu_u": -1, "gpu_u": -1}
        self.stop_event = threading.Event()

    def start(self):
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        while not self.stop_event.is_set():
            start = time.monotonic()
            # Reuse original LHM data collector (same sensor matching).
            try:
                result = get_lhm_stats()
                with self.lock:
                    self.latest = result
            except Exception:
                pass
            self.stop_event.wait(max(0.0, USAGE_PERIOD - (time.monotonic() - start)))

    def snapshot(self):
        with self.lock:
            return dict(self.latest)

def main():
    parser = argparse.ArgumentParser(description="Desktop gadget V2 host telemetry")
    parser.add_argument("--port", help="Optional explicit COM port; useful with two gadgets attached")
    parser.add_argument("--fps-test", action="store_true", help="Test RTSS without connecting to the gadget")
    args = parser.parse_args()
    if args.fps_test:
        try:
            while True:
                get_rtss_stats(debug=True)
                time.sleep(1.0)
        except KeyboardInterrupt:
            return

    start_display_power_watcher()
    hardware = HardwareWorker()
    hardware.start()
    ser = None
    rx = bytearray()
    pending = []
    fps_readout = FpsReadout()
    next_audio = next_fps = next_usage = next_slow = 0.0

    try:
        while True:
            if ser is None or not ser.is_open:
                port = args.port or find_rp2040_port()
                if not port:
                    time.sleep(1.0)
                    continue
                try:
                    ser = serial.Serial(port, BAUD, timeout=0, write_timeout=0.2)
                    print(f"Connected to {port}")
                except Exception:
                    ser = None
                    time.sleep(1.0)
                    continue
                rx.clear()
                pending.clear()
                fps_readout = FpsReadout()
                next_audio = next_fps = next_usage = next_slow = 0.0

            try:
                # Nonblocking receive and newline framing.
                if ser.in_waiting:
                    rx.extend(ser.read(min(ser.in_waiting, 512)))
                while b"\n" in rx:
                    line, _, tail = rx.partition(b"\n")
                    rx = bytearray(tail)
                    cmd = line.decode("utf-8", errors="ignore").strip()
                    if cmd in ("FINE:+1", "FINE:-1") and len(pending) < 64:
                        pending.append(1 if cmd.endswith("+1") else -1)
                if len(rx) > 512:
                    rx.clear()

                now = time.monotonic()
                if now >= next_audio:
                    next_audio = now + AUDIO_PERIOD
                    try:
                        # Always follow the currently selected endpoint.
                        vol_if = get_volume_interface()
                        # Discard queued adjustments if there is no endpoint.
                        for step in pending:
                            cur = vol_if.GetMasterVolumeLevelScalar()
                            val = max(0.0, min(1.0, cur + step * 0.01))
                            vol_if.SetMasterVolumeLevelScalar(val, None)
                        v = int(round(vol_if.GetMasterVolumeLevelScalar() * 100))
                        m = int(vol_if.GetMute())
                    except Exception:
                        v = m = -1
                    finally:
                        pending.clear()
                    write_fields(ser, V=v, M=m)

                if now >= next_fps:
                    next_fps = now + FPS_PERIOD
                    # Read the SDK-defined RTSS application fields.
                    # Zero is unavailable by convention; not a measured 0 FPS.
                    f, avg, frame_ms, low, _ = get_rtss_stats()
                    smooth_fps, smooth_ms = fps_readout.update(now, f, frame_ms)
                    # F/FT remain compatible with existing firmware; FR adds
                    # the unfiltered history sample for updated firmware.
                    write_fields(ser, F=smooth_fps, FT=f"{smooth_ms:.3f}",
                                 FR=f if f > 0 else -1, F1=low)

                if now >= next_usage:
                    next_usage = now + USAGE_PERIOD
                    stats = hardware.snapshot()
                    write_fields(ser, U=stats["cpu_u"], L=stats["gpu_u"])

                if now >= next_slow:
                    next_slow = now + SLOW_PERIOD
                    stats = hardware.snapshot()
                    write_fields(ser, C=stats["cpu_t"], G=stats["gpu_t"],
                                 R=int(round(psutil.virtual_memory().percent)),
                                 T=datetime.now().strftime("%H%M"), S=monitor_on)
            except (serial.SerialException, OSError):
                try:
                    ser.close()
                except Exception:
                    pass
                ser = None
                continue
            time.sleep(0.005)
    finally:
        hardware.stop_event.set()
        if ser is not None:
            ser.close()

if __name__ == "__main__":
    main()
