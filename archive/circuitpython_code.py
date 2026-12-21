# Historical single-core prototype, superseded by Arduino C++.
import time
import board
import digitalio
import analogio
import usb_cdc
import usb_hid
from adafruit_hid.consumer_control import ConsumerControl
from adafruit_hid.consumer_control_code import ConsumerControlCode

# ---------------- PINOUT ----------------
# Digit Anodes (Common Anode: True = ON)
digit_pins = [board.GP0, board.GP1, board.GP2, board.GP3]
digits = []
for p in digit_pins:
   d = digitalio.DigitalInOut(p)
   d.direction = digitalio.Direction.OUTPUT
   d.value = False
   digits.append(d)

# Segment Cathodes A, B, C, D, E, F, G, DP (Common Anode: False = ON)
seg_pins = [
   board.GP4, board.GP5, board.GP6, board.GP7,
   board.GP8, board.GP9, board.GP10, board.GP11,
]
segments = []
for p in seg_pins:
   s = digitalio.DigitalInOut(p)
   s.direction = digitalio.Direction.OUTPUT
   s.value = True
   segments.append(s)

# Rotary Encoder (GP12=CLK, GP13=DT, GP14=SW)
enc_clk = digitalio.DigitalInOut(board.GP12)
enc_clk.direction = digitalio.Direction.INPUT
enc_clk.pull = digitalio.Pull.UP

enc_dt = digitalio.DigitalInOut(board.GP13)
enc_dt.direction = digitalio.Direction.INPUT
enc_dt.pull = digitalio.Pull.UP

enc_sw = digitalio.DigitalInOut(board.GP14)
enc_sw.direction = digitalio.Direction.INPUT
enc_sw.pull = digitalio.Pull.UP

# Dedicated Mode Button (GP15)
mode_btn = digitalio.DigitalInOut(board.GP15)
mode_btn.direction = digitalio.Direction.INPUT
mode_btn.pull = digitalio.Pull.UP

# Photoresistor (LDR) on GP26 (ADC0)
ldr = analogio.AnalogIn(board.GP26)

# USB HID Media Control & Data Serial
cc = ConsumerControl(usb_hid.devices)
serial = usb_cdc.data

# ---------------- FONT (Active-Low Bits: A B C D E F G DP) ----------------
# 1 = segment ON in this map; inverted when written to Common Anode cathodes
FONT = {
   ' ': 0b00000000,
   '0': 0b11111100,
   '1': 0b01100000,
   '2': 0b11011010,
   '3': 0b11110010,
   '4': 0b01100110,
   '5': 0b10110110,
   '6': 0b10111110,
   '7': 0b11100000,
   '8': 0b11111110,
   '9': 0b11110110,
   'C': 0b10011100,
   'c': 0b00011010,
   'G': 0b10111100,
   'L': 0b00011100,
   'U': 0b01111100,  # Used for V (Volume) and U (Usage)
   'o': 0b00111010,  # lowercase o (for Uo)
   't': 0b00011110,  # lowercase t (for Ct / Gt)
   'r': 0b00001010,  # lowercase r (for rU)
   'F': 0b10001110,  # F (for FP / OFF)
   'P': 0b11001110,  # P (for FP)
   'H': 0b01101110,  # H (for HI)
   'I': 0b01100000,  # I (for HI)
   'O': 0b11111100,  # O (for OFF)
   '-': 0b00000010,
}

# ---------------- STATE ----------------
MODE_COUNT = 8
# 0=Vol, 1=CPU Temp, 2=GPU Temp, 3=CPU Use, 4=GPU Use, 5=RAM, 6=FPS, 7=Time
mode = 0
last_vol = None

data = {
   'V': 0, 'M': 0, 'C': 0, 'G': 0, 'U': 0,
   'L': 0, 'R': 0, 'F': 0, 'T': '0000', 'S': 1
}

serial_buf = b""
wake_until = 0.0

# Encoder & button tracking
last_clk = enc_clk.value
last_sw = enc_sw.value
last_mode_btn = mode_btn.value
last_mb_time = 0.0
sw_turned = False
click_count = 0
last_click_time = 0.0
DOUBLE_CLICK_WINDOW = 0.35

# Display multiplexing & cache
current_digit = 0
last_mux = time.monotonic()
MUX_PERIOD = 0.003  # 3 ms per digit (~83 Hz full refresh, reduced ghosting)
cached_frame = [(' ', False), (' ', False), (' ', False), (' ', False)]
last_frame_update = -1.0
brightness = 1.0

# ---------------- HELPERS ----------------
def parse_line(line):
   global mode, last_vol
   try:
       parts = line.decode("utf-8").strip().split(",")
       for part in parts:
           if ":" in part:
               k, v = part.split(":", 1)
               if k == 'T':
                   data['T'] = v.zfill(4)[:4]
               else:
                   data[k] = int(v)
       # Auto-switch to Volume mode when PC volume or mute changes
       if last_vol is not None and (data['V'] != last_vol[0] or data['M'] != last_vol[1]):
           mode = 0
       last_vol = (data['V'], data['M'])
   except Exception:
       pass

def read_serial():
   global serial_buf
   if serial and serial.in_waiting:
       serial_buf += serial.read(serial.in_waiting)
       while b"\n" in serial_buf:
           line, serial_buf = serial_buf.split(b"\n", 1)
           if line:
               parse_line(line)

def two_digit(val):
   v = int(val)
   if v >= 100:
       return "HI"
   return f"{max(0, v):02}"

def format_display(now):
   if mode == 0:  # Volume -> Uo99 / UoHI / OFF
       if data['M']:
           return [('O', False), ('F', False), ('F', False), (' ', False)]
       s = "Uo" + two_digit(data['V'])
       return [(ch, False) for ch in s]
   elif mode == 1:  # CPU Temp -> Ct52 / CtHI
       s = "Ct" + two_digit(data['C'])
       return [(ch, False) for ch in s]
   elif mode == 2:  # GPU Temp -> Gt61 / GtHI
       s = "Gt" + two_digit(data['G'])
       return [(ch, False) for ch in s]
   elif mode == 3:  # CPU Usage -> CU23 / CUHI
       s = "CU" + two_digit(data['U'])
       return [(ch, False) for ch in s]
   elif mode == 4:  # GPU Load/Usage -> GL99 / GLHI
       s = "GL" + two_digit(data['L'])
       return [(ch, False) for ch in s]
   elif mode == 5:  # RAM Usage -> rU48 / rUHI
       s = "rU" + two_digit(data['R'])
       return [(ch, False) for ch in s]
   elif mode == 6:  # FPS -> FP99 / FPHI
       s = "FP" + two_digit(data['F'])
       return [(ch, False) for ch in s]
   else:  # Time with blinking middle decimal point
       t = data['T']
       blink = (int(now * 2) % 2 == 0)
       return [(t[0], False), (t[1], blink), (t[2], False), (t[3], False)]

def all_digits_off():
   for d in digits:
       d.value = False

def show_digit(idx, char, dp, brightness):
   all_digits_off()
   for s in segments:
       s.value = True
   if brightness <= 0.05:
       return
   pattern = FONT.get(char, 0)
   if dp:
       pattern |= 0b00000001
   for i in range(8):
       bit_on = (pattern >> (7 - i)) & 1
       segments[i].value = not bit_on  # Active-low cathodes
   digits[idx].value = True

# ---------------- MAIN LOOP ----------------
while True:
   now = time.monotonic()
   read_serial()

   # 1. Dedicated Mode Button (GP15) with non-blocking debounce
   mb = mode_btn.value
   if mb != last_mode_btn and (now - last_mb_time) > 0.05:
       last_mb_time = now
       if not mb:  # Pressed (active-low)
           mode = (mode + 1) % MODE_COUNT
           wake_until = now + 5.0
           last_frame_update = -1.0  # Instant display update
       last_mode_btn = mb

   # 2. Rotary Encoder Turn (GP12/GP13)
   clk = enc_clk.value
   if clk != last_clk and not clk:
       cw = enc_dt.value  # Flip to `not enc_dt.value` if direction is reversed
       mode = 0
       wake_until = now + 5.0
       last_frame_update = -1.0
       if not enc_sw.value:
           # Push + Turn: fine-tune via serial command to PC
           sw_turned = True
           if serial:
               serial.write(b"FINE:+1\n" if cw else b"FINE:-1\n")
       else:
           # Normal Turn: standard Windows HID volume step (2% per click)
           cc.send(ConsumerControlCode.VOLUME_INCREMENT if cw else ConsumerControlCode.VOLUME_DECREMENT)
   last_clk = clk

   # 3. Rotary Encoder Push Button (GP14)
   sw = enc_sw.value
   if sw != last_sw:
       if not sw:
           sw_turned = False
       else:
           if not sw_turned:
               click_count += 1
               last_click_time = now
       last_sw = sw

   if click_count > 0 and (now - last_click_time) > DOUBLE_CLICK_WINDOW:
       if click_count == 1:
           cc.send(ConsumerControlCode.MUTE)
       elif click_count == 2:
           cc.send(ConsumerControlCode.PLAY_PAUSE)
       elif click_count >= 3:
           cc.send(ConsumerControlCode.SCAN_NEXT_TRACK)
       click_count = 0

   # 4. Display Refresh + Cached Frame
   screen_on = (data['S'] != 0) or (now < wake_until)
   if not screen_on:
       all_digits_off()
   else:
       if (now - last_frame_update) >= 0.25:
           last_frame_update = now
           cached_frame = format_display(now)
           brightness = max(0.15, min(1.0, ldr.value / 50000.0))

       if (now - last_mux) >= MUX_PERIOD:
           last_mux = now
           ch, dp = cached_frame[current_digit]
           show_digit(current_digit, ch, dp, brightness)
           current_digit = (current_digit + 1) % 4
