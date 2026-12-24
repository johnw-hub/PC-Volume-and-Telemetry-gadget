# V2 host: faster independent telemetry intervals; V1 protocol and audio fix retained.
import time
import mmap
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

def get_rtss_fps():
   try:
       shm = mmap.mmap(-1, 65536, "RTSSSharedMemoryV2", access=mmap.ACCESS_READ)
       sig, ver, app_size, app_offset, app_count = struct.unpack_from("<IIIII", shm, 0)
       if sig != 0x52545353:  # 'RTSS'
           shm.close()
           return 0
       fps = 0
       for i in range(app_count):
           offset = app_offset + i * app_size
           t0, t1, frames = struct.unpack_from("<III", shm, offset + 260)
           if t1 > t0 and frames > 0:
               fps = max(fps, int(round(1000.0 * frames / (t1 - t0))))
       shm.close()
       return fps
   except Exception:
       return 0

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
AUDIO_PERIOD = 0.050
USAGE_PERIOD = 0.250
SLOW_PERIOD = 1.000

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
    args = parser.parse_args()

    start_display_power_watcher()
    hardware = HardwareWorker()
    hardware.start()
    ser = None
    rx = bytearray()
    pending = []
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
                    # Preserve the working original FPS reader exactly.
                    # Zero is unavailable by convention; not a measured 0 FPS.
                    f = get_rtss_fps()
                    write_fields(ser, F=f if f > 0 else -1)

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
