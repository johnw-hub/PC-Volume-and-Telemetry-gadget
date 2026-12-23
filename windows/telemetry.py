# Transcript reconstruction: last pasted version BEFORE proposed FPS fix. Not hardware-verified.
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

# ---------------- MAIN ----------------
def main():
   start_display_power_watcher()
   ser = None

   while True:
       if ser is None or not ser.is_open:
           port = find_rp2040_port()
           if port:
               try:
                   ser = serial.Serial(port, BAUD, timeout=0.05)
                   print(f"Connected to {port}")
               except Exception:
                   ser = None
           else:
               time.sleep(2.0)
               continue

       # Refresh the default playback endpoint each cycle so HDMI, Realtek,
       # headphones, etc. follow Windows without restarting telemetry.
       try:
           vol_if = get_volume_interface()
       except Exception:
           # Windows can briefly have no default endpoint during a switch.
           time.sleep(POLL_INTERVAL)
           continue

       # Handle fine-tune volume commands coming back from RP2040
       try:
           while ser.in_waiting:
               cmd = ser.readline().decode("utf-8", errors="ignore").strip()
               if cmd == "FINE:+1":
                   cur = vol_if.GetMasterVolumeLevelScalar()
                   vol_if.SetMasterVolumeLevelScalar(min(1.0, cur + 0.01), None)
               elif cmd == "FINE:-1":
                   cur = vol_if.GetMasterVolumeLevelScalar()
                   vol_if.SetMasterVolumeLevelScalar(max(0.0, cur - 0.01), None)
       except Exception:
           pass

       try:
           vol_pct = int(round(vol_if.GetMasterVolumeLevelScalar() * 100))
           muted = int(vol_if.GetMute())
       except Exception:
           # The endpoint may have changed or disappeared during this cycle.
           time.sleep(POLL_INTERVAL)
           continue
       ram_pct = int(round(psutil.virtual_memory().percent))
       stats = get_lhm_stats()
       fps = get_rtss_fps()
       hhmm = datetime.now().strftime("%H%M")

       packet = (
           f"V:{vol_pct},M:{muted},C:{stats['cpu_t']},G:{stats['gpu_t']},"
           f"U:{stats['cpu_u']},L:{stats['gpu_u']},R:{ram_pct},F:{fps},"
           f"T:{hhmm},S:{monitor_on}\n"
       )
       try:
           ser.write(packet.encode("utf-8"))
       except Exception:
           ser = None
           continue

       time.sleep(POLL_INTERVAL)

if __name__ == "__main__":
   main()
