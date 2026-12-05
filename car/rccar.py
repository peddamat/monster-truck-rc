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
"""

from machine import Pin, PWM
import network
import espnow
import utime

# ---- Settings ---------------------------------------------------------------
THROTTLE_IDX = 2      # 2 = left stick vertical, 5 = right stick vertical
STEER_IDX    = 4      # 4 = right stick horizontal, 1 = left stick horizontal
INVERT_THROTTLE = False   # flip if stick up drives backwards
INVERT_STEER    = False   # flip if steering is mirrored
INVERT_LEFT     = False   # flip if only the left side runs backwards
INVERT_RIGHT    = False   # flip if only the right side runs backwards
STEER_PCT    = 100    # steering authority, e.g. 60 to calm it down
DEADZONE     = 100    # ADC counts around stick centre
PWM_FREQ     = 1000   # Hz
WIFI_CHANNEL = 1      # tx.py uses channel 1
DEBUG        = True   # print stick values ~4x/s over USB (harmless on battery)
# ------------------------------------------------------------------------------

SPAN = 2048
FULL = 65535

R_FWD = PWM(Pin(5), freq=PWM_FREQ, duty_u16=0)
R_REV = PWM(Pin(6), freq=PWM_FREQ, duty_u16=0)
L_FWD = PWM(Pin(7), freq=PWM_FREQ, duty_u16=0)
L_REV = PWM(Pin(10), freq=PWM_FREQ, duty_u16=0)

led = Pin(8, Pin.OUT, value=1)   # SuperMini blue LED, active low

def motors_off():
  for p in (R_FWD, R_REV, L_FWD, L_REV):
    p.duty_u16(0)

def clamp(v):
  return max(-SPAN, min(SPAN, v))

def drive(fwd, rev, cmd):
  # cmd is -SPAN..+SPAN, positive = forward. Drive-coast PWM.
  if -DEADZONE < cmd < DEADZONE:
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

# ---- Wi-Fi / ESP-NOW ---------------------------------------------------------
sta = network.WLAN(network.STA_IF)
sta.active(True)
mac_address = ':'.join('%02x' % b for b in sta.config('mac'))
print("MAC address of the receiver:", mac_address)

def wifi_reset():
  global sta
  s = network.WLAN(network.WLAN.IF_STA); s.active(False)
  ap = network.WLAN(network.WLAN.IF_AP); ap.active(False)
  sta = network.WLAN(network.STA_IF)
  sta.active(True)
  while not sta.active():
    utime.sleep_ms(100)
  sta.config(channel=WIFI_CHANNEL, pm=sta.PM_NONE, reconnects=0)
  sta.disconnect()

wifi_reset()
e = espnow.ESPNow()

def enow_reset():
  try:
    e.active(True)
  except OSError as err:
    print("Failed to initialize ESP-NOW:", err)
    raise

enow_reset()

# Stick centres are learned from the first good packet, so keep the sticks
# centred when you power up. Falls back to 2047 if a stick reads off-centre.
centre_thr = None
centre_steer = None

def learn(v):
  return v if 1500 < v < 2600 else 2047

# ---- Main loop ---------------------------------------------------------------
while True:
  try:
    host, msg = e.recv(500)   # 500 ms failsafe timeout
    if msg is None:
      motors_off()
      led.value(0 if (utime.ticks_ms() % 200) < 100 else 1)   # fast blink
      e.active(False)
      wifi_reset()
      enow_reset()
      continue

    try:
      v = [int(x) for x in msg.decode().split(",")]
    except (ValueError, UnicodeError):
      print("bad:", len(msg), msg[:60])
      continue
    if len(v) != 10:
      print("fields:", len(v), msg[:60])
      continue

    if centre_thr is None:
      centre_thr = learn(v[THROTTLE_IDX])
      centre_steer = learn(v[STEER_IDX])
      print("Centres:", centre_thr, centre_steer)

    led.value(0 if (utime.ticks_ms() % 750) < 375 else 1)    # slow blink

    # Stick up reads low on the CyberBrick remote, so forward = centre - value
    throttle = clamp(centre_thr - v[THROTTLE_IDX])
    steer = clamp((centre_steer - v[STEER_IDX]) * STEER_PCT // 100)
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

    drive(L_FWD, L_REV, left)
    drive(R_FWD, R_REV, right)

    if DEBUG and utime.ticks_ms() % 250 < 20:
      print(v[THROTTLE_IDX], v[STEER_IDX], throttle, steer, left, right)

  except OSError as err:
    print("Error:", err)
    motors_off()
    utime.sleep_ms(500)
    e.active(False)
    wifi_reset()
    enow_reset()

  except KeyboardInterrupt:
    print("Stopping receiver...")
    motors_off()
    e.active(False)
    sta.active(False)
    break