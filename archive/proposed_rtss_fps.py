# Historical, unverified proposed replacement for get_rtss_fps(); NOT a standalone script.
# Offsets and header layout require validation. Source comments intentionally retained.
def get_rtss_fps():
   try:
       # Read the header first so we know the exact buffer size needed
       with mmap.mmap(-1, 32, "RTSSSharedMemoryV2", access=mmap.ACCESS_READ) as hdr:
           sig, ver, app_size, app_offset, app_count = struct.unpack_from("<IIIII", hdr, 0)
       if sig != 0x52545353 or app_count == 0:  # 'RTSS'
           return 0

       total_size = app_offset + app_count * app_size
       with mmap.mmap(-1, total_size, "RTSSSharedMemoryV2", access=mmap.ACCESS_READ) as shm:
           fps = 0
           for i in range(app_count):
               offset = app_offset + i * app_size
               # +260 = dwFlags (4B), +264 = dwTime0 (4B), +268 = dwTime1 (4B), +272 = dwFrames (4B)
               # Note: szName is 260 bytes (offset + 4..263), dwFlags is offset + 264
               t0, t1, frames = struct.unpack_from("<III", shm, offset + 268)
               if t1 > t0 and frames > 0:
                   fps = max(fps, int(round(1000.0 * frames / (t1 - t0))))
           return fps
   except Exception as e:
       print(f"RTSS error: {e}")
       return 0
