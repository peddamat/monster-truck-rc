"""
RC car receiver for an ESP32-C3 SuperMini driving the car's stock DA7886
H-bridge drivers, controlled by the official CyberBrick standard remote
running rotorman's ESP-NOW transmitter script (tx.py).

Adapted from rxbulldozer.py in the espnowdemo branch of:
https://github.com/rotorman/CyberBrick_Controller_Core
Copyright (C) 2025, Risto Koiva
License GPL-3.0: https://www.gnu.org/licenses/gpl-3.0.html

Remote packet: ASCII CSV of 10 values from tx.py
  0 L1 3-way switch (selects which receiver MAC tx.py sends to)
  1 L2 left stick horizontal    2 L3 left stick vertical   (0..4095)
  3 R1 slider                   4 R2 right stick horizontal
  5 R3 right stick vertical     6 K1 button (0 = pressed)  7-9 unused
Arcade drive: one stick forward/back, the other steers.

Wiring (SuperMini GPIO -> DA7886 pin), as built:
  GPIO5 -> right driver pin 2 (FI, forward)
  GPIO6 -> right driver pin 1 (BI, reverse)
  GPIO7 -> left driver pin 2 (FI, forward)
  GPIO9 -> left driver pin 1 (BI, reverse)   (GPIO9 is the BOOT strapping pin)
  GND   -> board V-
See docs/hardware.md for the driver pinout and the GPIO9 caveat.

Web interface: the car can run a Wi-Fi access point (WEB_SSID) on the
ESP-NOW channel and serve a setup page at http://192.168.4.1 (webui.py +
index.html) for live tuning, telemetry and over-the-air updates. Holding the
remote's button for 3 s with the sticks centred toggles the access point.
"""

from machine import Pin, PWM, ADC, Timer
import machine
import network
import espnow
import utime
import json
import os
import gc

# ---- Settings ---------------------------------------------------------------
# These are the defaults. Changes saved from the web page go to config.json
# and override them at boot ("Reset to defaults" on the page deletes it).
THROTTLE_IDX = 2      # 2 = left stick vertical, 5 = right stick vertical
STEER_IDX    = 4      # 4 = right stick horizontal, 1 = left stick horizontal
INVERT_THROTTLE = False   # flip if stick up drives backwards
INVERT_STEER    = False   # flip if steering is mirrored
INVERT_LEFT     = False   # flip if only the left side runs backwards
INVERT_RIGHT    = False   # flip if only the right side runs backwards
STEER_PCT    = 100    # steering authority, e.g. 60 to calm it down
MAX_PCT      = 100    # top-speed limit for both sides, in percent
RAMP_MS      = 0      # ms from stop to full power; 0 = off. Cuts current spikes
DEADZONE     = 100    # ADC counts around stick centre
PWM_FREQ     = 1000   # Hz
WIFI_CHANNEL = 1      # tx.py uses channel 1
DEBUG        = True   # print stick values ~4x/s over USB (harmless on battery)

# Web interface (Wi-Fi access point, always on WIFI_CHANNEL)
WEB_AT_BOOT   = True            # start the access point at power-up
WEB_SSID      = 'monster-truck'
WEB_PASSWORD  = 'monstertruck'  # WPA2, 8-63 characters. Change it!
WEB_TIMEOUT_S = 300   # AP off after this long with no phone connected; 0 = never

# Power saving
CPU_MHZ      = 80     # 80 or 160. 80 is plenty for ESP-NOW and the web page
WIFI_TXPOWER = 20     # dBm, 2..20. tx.py waits for our ACKs, so lowering this
                      # shortens range; it mostly saves power while the AP is on
LED_ENABLE   = True   # status LED blinking (a few mA)
IDLE_SLEEP_S = 120    # no remote for this long -> light-sleep duty cycle; 0 = off
SLEEP_MS     = 3000   # light-sleep time per cycle while idle
LISTEN_MS    = 1000   # radio-on time per cycle while idle (remote wake-up window)

# Battery monitor: 2S pack -> 100k/33k divider -> ADC pin (docs/hardware.md)
BATT_PIN       = -1    # ADC GPIO 0, 1, 3 or 4; -1 = no monitor fitted
BATT_DIV_X1000 = 4030  # (R1 + R2) / R2 x 1000; calibrate from the web page
BATT_CELLS     = 2
BATT_WARN_MV   = 7000  # pack mV: below this, top speed drops to LOW_BATT_PCT
BATT_CUTOFF_MV = 6400  # pack mV: below this for 5 s, motors off + sleep until
                       # power-cycled (3.2 V/cell protects the LiPo)
LOW_BATT_PCT   = 50
# ------------------------------------------------------------------------------

# Validation for every setting the web page may change:
# ('b',) bool, ('i', lo, hi) int range, ('c', choices), ('s', min_len, max_len)
PARAMS = {
  'THROTTLE_IDX': ('c', (1, 2, 3, 4, 5)),
  'STEER_IDX': ('c', (1, 2, 3, 4, 5)),
  'INVERT_THROTTLE': ('b',),
  'INVERT_STEER': ('b',),
  'INVERT_LEFT': ('b',),
  'INVERT_RIGHT': ('b',),
  'STEER_PCT': ('i', 0, 200),
  'MAX_PCT': ('i', 10, 100),
  'RAMP_MS': ('i', 0, 3000),
  'DEADZONE': ('i', 0, 1000),
  'PWM_FREQ': ('i', 100, 20000),
  'WIFI_CHANNEL': ('i', 1, 13),
  'DEBUG': ('b',),
  'WEB_AT_BOOT': ('b',),
  'WEB_SSID': ('s', 1, 32),
  'WEB_PASSWORD': ('s', 8, 63),
  'WEB_TIMEOUT_S': ('i', 0, 86400),
  'CPU_MHZ': ('c', (80, 160)),
  'WIFI_TXPOWER': ('i', 2, 20),
  'LED_ENABLE': ('b',),
  'IDLE_SLEEP_S': ('i', 0, 86400),
  'SLEEP_MS': ('i', 500, 30000),
  'LISTEN_MS': ('i', 300, 10000),
  'BATT_PIN': ('c', (-1, 0, 1, 3, 4)),
  'BATT_DIV_X1000': ('i', 1000, 20000),
  'BATT_CELLS': ('i', 1, 4),
  'BATT_WARN_MV': ('i', 2000, 20000),
  'BATT_CUTOFF_MV': ('i', 2000, 20000),
  'LOW_BATT_PCT': ('i', 10, 100),
}
DEFAULTS = {k: globals()[k] for k in PARAMS}

SPAN = 2048
FULL = 65535
FAILSAFE_MS = 500
MOTOR_PINS = (5, 6, 7, 10)   # right FI, right BI, left FI, left BI
CONFIG_FILE = 'config.json'
OTA_MARKER = 'ota_pending'   # written by webui.py, read by main.py
HEALTHY_MS = 15000           # uptime after which an OTA update counts as good
BUTTON_MS = 3000             # remote button hold time to toggle the AP
BATT_WARN_HOLD_MS = 3000     # filters motor-load voltage sag
BATT_CUTOFF_HOLD_MS = 5000
LIPO_CURVE = ((3300, 0), (3500, 10), (3700, 40), (3800, 60),
              (3900, 75), (4000, 85), (4200, 100))

# ---- Motors (first, so the drivers see 0 before anything else runs) ---------
MOTORS = ()
driving = False
out_l = out_r = 0

def motors_init():
  global MOTORS, R_FWD, R_REV, L_FWD, L_REV
  MOTORS = tuple(PWM(Pin(n), freq=PWM_FREQ, duty_u16=0) for n in MOTOR_PINS)
  R_FWD, R_REV, L_FWD, L_REV = MOTORS

def motors_release():
  # LEDC stops in light sleep, so park the pins as plain low outputs instead.
  global MOTORS
  for p in MOTORS:
    p.deinit()
  MOTORS = ()
  for n in MOTOR_PINS:
    Pin(n, Pin.OUT, value=0)

motors_init()

led = Pin(8, Pin.OUT, value=1)   # SuperMini blue LED, active low

def motors_off():
  global driving, out_l, out_r
  driving = False
  out_l = out_r = 0
  for p in MOTORS:
    p.duty_u16(0)

def clamp(v):
  return max(-SPAN, min(SPAN, v))

def drive(fwd, rev, cmd):
  # cmd is -SPAN..+SPAN, positive = forward. Drive-coast PWM.
  if cmd == 0:
    fwd.duty_u16(0)
    rev.duty_u16(0)
    return
  duty = min(abs(cmd) * FULL // SPAN, FULL)
  if cmd > 0:
    rev.duty_u16(0)
    fwd.duty_u16(duty)
  else:
    fwd.duty_u16(0)
    rev.duty_u16(duty)

def ramp(cur, tgt, step):
  # Only speeding up is rate-limited; slowing down and stopping are immediate.
  if cur < 0 < tgt or tgt < 0 < cur:
    cur = 0
  if tgt > cur >= 0:
    return min(tgt, cur + step)
  if tgt < cur <= 0:
    return max(tgt, cur - step)
  return tgt

def mix(thr_raw, steer_raw, limit_pct):
  # Stick up reads low on the CyberBrick remote, so forward = centre - value
  throttle = clamp(centre_thr - thr_raw)
  steer = clamp((centre_steer - steer_raw) * STEER_PCT // 100)
  if INVERT_THROTTLE:
    throttle = -throttle
  if INVERT_STEER:
    steer = -steer
  left = clamp(throttle + steer)
  right = clamp(throttle - steer)
  if INVERT_LEFT:
    left = -left
  if INVERT_RIGHT:
    right = -right
  # Deadzone before the speed limit so MAX_PCT doesn't widen it.
  if -DEADZONE < left < DEADZONE:
    left = 0
  if -DEADZONE < right < DEADZONE:
    right = 0
  return throttle, steer, left * limit_pct // 100, right * limit_pct // 100

# Hardware-timer failsafe: stops the motors even while the main loop is busy
# (web requests, flash writes), so the 500 ms rule doesn't depend on the loop.
def watchdog(_t):
  if driving and utime.ticks_diff(utime.ticks_ms(), last_rx) > FAILSAFE_MS:
    motors_off()

def led_blink(period, on):
  if LED_ENABLE:
    led.value(0 if (utime.ticks_ms() % period) < on else 1)
  else:
    led.value(1)

# ---- Settings persistence ----------------------------------------------------
def check(name, val):
  spec = PARAMS[name]
  kind = spec[0]
  if kind == 'b':
    ok = isinstance(val, bool)
  elif kind == 's':
    ok = isinstance(val, str) and spec[1] <= len(val) <= spec[2]
  else:
    ok = isinstance(val, int) and not isinstance(val, bool)
    if ok:
      ok = val in spec[1] if kind == 'c' else spec[1] <= val <= spec[2]
  if not ok:
    raise ValueError('invalid value for %s: %r' % (name, val))
  return val

def replace_file(src, dst):
  try:
    os.rename(src, dst)
  except OSError:
    os.remove(dst)
    os.rename(src, dst)

def save_config():
  g = globals()
  d = {k: g[k] for k in PARAMS if g[k] != DEFAULTS[k]}
  with open(CONFIG_FILE + '.tmp', 'w') as f:
    json.dump(d, f)
  replace_file(CONFIG_FILE + '.tmp', CONFIG_FILE)

def load_config():
  try:
    with open(CONFIG_FILE) as f:
      d = json.load(f)
  except (OSError, ValueError):
    return
  for k in d:
    try:
      globals()[k] = check(k, d[k])
    except (KeyError, ValueError):
      print('config.json: ignoring', k)

def get_config():
  g = globals()
  return {'values': {k: g[k] for k in PARAMS}, 'defaults': DEFAULTS,
          'params': PARAMS}

def apply(names):
  global radio_restart
  if 'PWM_FREQ' in names:
    for p in MOTORS:
      p.freq(PWM_FREQ)
  if 'CPU_MHZ' in names:
    machine.freq(CPU_MHZ * 1000000)
  if 'BATT_PIN' in names:
    batt_init()
  if 'THROTTLE_IDX' in names or 'STEER_IDX' in names:
    recenter()
  if 'WIFI_TXPOWER' in names:
    set_txpower()
  for k in ('WIFI_CHANNEL', 'WEB_SSID', 'WEB_PASSWORD'):
    if k in names:
      # Deferred to the main loop so the HTTP reply goes out first.
      radio_restart = True

def set_config(values, save=False):
  g = globals()
  new = {}
  for k in values:
    if k not in PARAMS:
      raise ValueError('unknown setting: %s' % k)
    new[k] = check(k, values[k])
  merged = {k: new.get(k, g[k]) for k in PARAMS}
  if merged['THROTTLE_IDX'] == merged['STEER_IDX']:
    raise ValueError('throttle and steering must use different inputs')
  if merged['BATT_CUTOFF_MV'] >= merged['BATT_WARN_MV']:
    raise ValueError('battery cutoff must be below the warning level')
  changed = [k for k in new if new[k] != g[k]]
  g.update(new)
  apply(changed)
  if save:
    save_config()
  return get_config()

def reset_config():
  try:
    os.remove(CONFIG_FILE)
  except OSError:
    pass
  return set_config(DEFAULTS)

load_config()
apply(('PWM_FREQ', 'CPU_MHZ'))

# ---- Battery monitor ---------------------------------------------------------
batt_adc = None
batt_mv = 0          # filtered pack voltage; 0 = no monitor / no reading
batt_low = False     # speed limited
batt_warn_ms = None
batt_cut_ms = None

def batt_init():
  global batt_adc, batt_mv, batt_low, batt_warn_ms, batt_cut_ms
  batt_adc = ADC(Pin(BATT_PIN), atten=ADC.ATTN_11DB) if BATT_PIN >= 0 else None
  batt_mv = 0
  batt_low = False
  batt_warn_ms = batt_cut_ms = None

def batt_pct():
  c = batt_mv // BATT_CELLS
  lo_v, lo_p = LIPO_CURVE[0]
  if c <= lo_v:
    return 0
  for hi_v, hi_p in LIPO_CURVE[1:]:
    if c <= hi_v:
      return lo_p + (c - lo_v) * (hi_p - lo_p) // (hi_v - lo_v)
    lo_v, lo_p = hi_v, hi_p
  return 100

def batt_update(now):
  # Returns True when the pack has been below the cutoff long enough.
  global batt_mv, batt_low, batt_warn_ms, batt_cut_ms
  if batt_adc is None:
    return False
  mv = batt_adc.read_uv() // 1000 * BATT_DIV_X1000 // 1000
  if mv < 1000:
    # Divider not connected, or running from USB with the pack unplugged.
    batt_mv = 0
    batt_low = False
    batt_warn_ms = batt_cut_ms = None
    return False
  batt_mv = mv if batt_mv == 0 else batt_mv + (mv - batt_mv) // 8
  if batt_mv < BATT_CUTOFF_MV:
    if batt_cut_ms is None:
      batt_cut_ms = now
    elif utime.ticks_diff(now, batt_cut_ms) >= BATT_CUTOFF_HOLD_MS:
      return True
  else:
    batt_cut_ms = None
  if batt_mv < BATT_WARN_MV:
    if batt_warn_ms is None:
      batt_warn_ms = now
    elif utime.ticks_diff(now, batt_warn_ms) >= BATT_WARN_HOLD_MS:
      batt_low = True
  else:
    batt_warn_ms = None
    if batt_mv > BATT_WARN_MV + 200:
      batt_low = False
  return False

batt_init()

# ---- Wi-Fi / ESP-NOW ---------------------------------------------------------
sta = network.WLAN(network.STA_IF)
sta.active(True)
mac_address = ':'.join('%02x' % b for b in sta.config('mac'))
print("MAC address of the receiver:", mac_address)

ap = network.WLAN(network.AP_IF)
ap_on = False          # wanted state of the web access point
radio_restart = False

def set_txpower():
  try:
    sta.config(txpower=WIFI_TXPOWER)
  except (OSError, ValueError) as err:
    print("txpower:", err)

def wifi_reset():
  global sta, ap
  sta = network.WLAN(network.STA_IF); sta.active(False)
  ap = network.WLAN(network.AP_IF); ap.active(False)
  sta.active(True)
  while not sta.active():
    utime.sleep_ms(100)
  sta.config(channel=WIFI_CHANNEL, pm=sta.PM_NONE, reconnects=0)
  sta.disconnect()
  if ap_on:
    # The AP shares the single radio, so it must sit on the ESP-NOW channel.
    ap.active(True)
    ap.config(ssid=WEB_SSID, password=WEB_PASSWORD, channel=WIFI_CHANNEL,
              authmode=network.AUTH_WPA2_PSK, max_clients=2)
  set_txpower()

wifi_reset()
e = espnow.ESPNow()

def enow_reset():
  try:
    e.active(True)
  except OSError as err:
    print("Failed to initialize ESP-NOW:", err)
    raise

enow_reset()

def radio_reset():
  e.active(False)
  wifi_reset()
  enow_reset()

# Stick centres are learned from the first good packet, so keep the sticks
# centred when you power up. Falls back to 2047 if a stick reads off-centre.
centre_thr = None
centre_steer = None

def learn(v):
  return v if 1500 < v < 2600 else 2047

def recenter():
  global centre_thr, centre_steer
  motors_off()
  centre_thr = centre_steer = None

# ---- Web interface -----------------------------------------------------------
try:
  import webui
except ImportError:
  webui = None
  print("webui.py not found: web interface disabled")

boot_ms = utime.ticks_ms()
last_rx = utime.ticks_add(boot_ms, -FAILSAFE_MS - 1)
web_seen = boot_ms
pkt_count = bad_count = 0
last_v = None
last_host = None
throttle = steer = 0

def status():
  now = utime.ticks_ms()
  rssi = None
  if last_host is not None:
    try:
      rssi = e.peers_table[last_host][0]
    except (KeyError, AttributeError):
      pass
  try:
    clients = len(ap.status('stations')) if ap_on else 0
  except OSError:
    clients = 0
  rx_age = utime.ticks_diff(now, last_rx)
  return {
    'uptime_s': utime.ticks_diff(now, boot_ms) // 1000,
    'linked': rx_age < FAILSAFE_MS, 'rx_age_ms': rx_age,
    'packets': pkt_count, 'bad': bad_count, 'rssi': rssi,
    'sticks': last_v, 'centres': [centre_thr, centre_steer],
    'throttle': throttle, 'steer': steer, 'left': out_l, 'right': out_r,
    'span': SPAN, 'batt_mv': batt_mv, 'batt_pct': batt_pct() if batt_mv else None,
    'batt_low': batt_low, 'cpu_mhz': machine.freq() // 1000000,
    'mem_free': gc.mem_free(), 'mac': mac_address, 'clients': clients,
  }

server = None
if webui is not None:
  server = webui.Server({
    'status': status, 'get_config': get_config, 'set_config': set_config,
    'reset_config': reset_config, 'recenter': recenter, 'stop': motors_off,
  })

def web_set(on):
  global ap_on, web_seen
  if server is None or on == ap_on:
    return
  motors_off()
  ap_on = on
  radio_reset()
  if on:
    server.start()
    web_seen = utime.ticks_ms()
    print("Web UI on: join Wi-Fi '%s', open http://192.168.4.1" % WEB_SSID)
  else:
    server.stop()
    print("Web UI off")

# ---- Power saving ------------------------------------------------------------
def nap():
  # Remote has been gone a while: radio off and light-sleep, waking
  # periodically to listen for it. Motor pins are held low throughout.
  motors_off()
  motors_release()
  led.value(1)
  e.active(False)
  sta.active(False)
  machine.lightsleep(SLEEP_MS)
  motors_init()
  radio_reset()

def battery_cutoff():
  motors_off()
  print("Battery %d mV below cutoff: shutting down until power-cycled" % batt_mv)
  if server is not None:
    server.stop()
  e.active(False)
  sta.active(False)
  ap.active(False)
  wd_timer.deinit()
  motors_release()
  while True:
    led.value(0)
    utime.sleep_ms(30)
    led.value(1)
    machine.lightsleep(10000)

def mark_healthy():
  # The new code (and firmware) survived HEALTHY_MS: keep it.
  try:
    os.remove(OTA_MARKER)
    print("OTA update confirmed")
  except OSError:
    pass
  try:
    import esp32
    esp32.Partition.mark_app_valid_cancel_rollback()
  except Exception:
    pass

wd_timer = Timer(0)
wd_timer.init(period=100, mode=Timer.PERIODIC, callback=watchdog)

if WEB_AT_BOOT:
  web_set(True)

# ---- Main loop ---------------------------------------------------------------
last_reset = boot_ms
last_ctrl = boot_ms
woke_ms = boot_ms
batt_ms = boot_ms
slow_ms = boot_ms
btn_ms = None
btn_done = False
healthy = False

while True:
  try:
    host, msg = e.recv(20 if ap_on else 50)
    now = utime.ticks_ms()

    if ap_on and server.poll():
      now = utime.ticks_ms()
    if radio_restart:
      radio_restart = False
      motors_off()
      radio_reset()

    if utime.ticks_diff(now, batt_ms) >= 100:
      batt_ms = now
      if batt_update(now):
        battery_cutoff()

    if utime.ticks_diff(now, slow_ms) >= 1000:
      slow_ms = now
      if not healthy and utime.ticks_diff(now, boot_ms) >= HEALTHY_MS:
        healthy = True
        mark_healthy()
      if ap_on and WEB_TIMEOUT_S:
        try:
          if ap.status('stations'):
            web_seen = now
        except OSError:
          pass
        if utime.ticks_diff(now, web_seen) >= WEB_TIMEOUT_S * 1000:
          web_set(False)
      gc.collect()

    if msg is None:
      silent = utime.ticks_diff(now, last_rx)
      if silent >= FAILSAFE_MS:
        motors_off()
        led_blink(200, 100)   # fast blink
        if not ap_on:
          # Resetting the radio would drop phones off the AP, so only do it
          # when the web interface is off.
          if (IDLE_SLEEP_S and silent >= IDLE_SLEEP_S * 1000
              and utime.ticks_diff(now, woke_ms) >= LISTEN_MS):
            nap()
            woke_ms = last_reset = utime.ticks_ms()
          elif utime.ticks_diff(now, last_reset) >= FAILSAFE_MS:
            radio_reset()
            last_reset = utime.ticks_ms()
      continue

    try:
      v = [int(x) for x in msg.decode().split(",")]
    except (ValueError, UnicodeError):
      bad_count += 1
      print("bad:", len(msg), msg[:60])
      continue
    if len(v) != 10:
      bad_count += 1
      print("fields:", len(v), msg[:60])
      continue

    pkt_count += 1
    last_v = v
    last_host = host
    if centre_thr is None:
      centre_thr = learn(v[THROTTLE_IDX])
      centre_steer = learn(v[STEER_IDX])
      print("Centres:", centre_thr, centre_steer)

    if batt_low:
      led_blink(1000, 100)    # short flash: battery low, speed limited
    else:
      led_blink(750, 375)     # slow blink

    limit = min(MAX_PCT, LOW_BATT_PCT) if batt_low else MAX_PCT
    throttle, steer, left, right = mix(v[THROTTLE_IDX], v[STEER_IDX], limit)

    # Remote button held with the car stopped toggles the web access point.
    if v[6] == 0 and left == 0 and right == 0:
      if btn_ms is None:
        btn_ms = now
      elif not btn_done and utime.ticks_diff(now, btn_ms) >= BUTTON_MS:
        btn_done = True
        web_set(not ap_on)
        now = utime.ticks_ms()
    else:
      btn_ms = None
      btn_done = False

    if RAMP_MS > 0:
      dt = min(utime.ticks_diff(now, last_ctrl), 100)
      step = max(1, SPAN * dt // RAMP_MS)
      left = ramp(out_l, left, step)
      right = ramp(out_r, right, step)
    last_ctrl = now
    last_rx = now

    drive(L_FWD, L_REV, left)
    drive(R_FWD, R_REV, right)
    out_l, out_r = left, right
    driving = True

    if DEBUG and utime.ticks_ms() % 250 < 20:
      print(v[THROTTLE_IDX], v[STEER_IDX], throttle, steer, left, right)

  except OSError as err:
    print("Error:", err)
    motors_off()
    utime.sleep_ms(500)
    radio_reset()

  except KeyboardInterrupt:
    print("Stopping receiver...")
    motors_off()
    wd_timer.deinit()
    if server is not None:
      server.stop()
    e.active(False)
    ap.active(False)
    sta.active(False)
    break
