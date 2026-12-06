#!/usr/bin/env python3
"""
Make an OTA-capable MicroPython image for the ESP32-C3 SuperMini from a stock
ESP32_GENERIC_C3 .bin (bootloader + partition table + app, flashed at 0).

The stock image has a single 'factory' app slot, so firmware can't be updated
over the air. MicroPython's own partitions-4MiB-ota.csv uses 1.5 MB slots,
which are too small for the ~1.7 MB C3 app. This script swaps in a table
with two 1.75 MB slots; MicroPython creates the 'vfs' filesystem in the
remaining flash (448 KB on 4 MB) by itself at boot.

Outputs, next to the input file:
  <name>-ota.bin   flash once over USB at 0x0 (after erase_flash)
  <name>-app.bin   app-only image for the web page's "Flash firmware"
                   (same as micropython.org's .app-bin)

Usage: python3 scripts/make_ota_firmware.py firmware/ESP32_GENERIC_C3-<ver>.bin
Part of monster-truck-rc. License GPL-3.0.
"""

import argparse
import hashlib
import os
import struct
import sys

TABLE_OFFSET = 0x8000
TABLE_SIZE = 0xC00
APP_OFFSET = 0x10000
ENTRY_MAGIC = b'\xaa\x50'
MD5_MAGIC = b'\xeb\xeb' + b'\xff' * 14
APP, DATA = 0x00, 0x01


def entry(name, ptype, subtype, offset, size):
  return (ENTRY_MAGIC + struct.pack('<BBII', ptype, subtype, offset, size)
          + name.encode().ljust(16, b'\0') + struct.pack('<I', 0))


def table(entries):
  body = b''.join(entries)
  body += MD5_MAGIC + hashlib.md5(body).digest()
  return body.ljust(TABLE_SIZE, b'\xff')


def parse(tbl):
  out = []
  for i in range(0, TABLE_SIZE, 32):
    e = tbl[i:i + 32]
    if e[:2] != ENTRY_MAGIC:
      break
    ptype, sub, off, size = struct.unpack('<BBII', e[2:12])
    out.append((e[12:28].rstrip(b'\0').decode(), ptype, sub, off, size))
  return out


def app_length(img):
  # esp_image_header_t (24 B), segments (8 B header + data), checksum padded
  # to 16 B, then an optional 32-byte SHA-256.
  n = 24
  for _ in range(img[1]):
    n += 8 + struct.unpack('<I', img[n + 4:n + 8])[0]
  n = (n + 16) & ~15
  return n + (32 if img[23] else 0)


def main():
  ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
  ap.add_argument('image', help='stock ESP32_GENERIC_C3 .bin (flashed at 0x0)')
  ap.add_argument('--flash-mb', type=int, default=4, help='flash size in MB (default 4)')
  ap.add_argument('--slot-kb', type=int, default=1792,
                  help='size of each OTA slot in KB, multiple of 64 (default 1792)')
  a = ap.parse_args()

  data = open(a.image, 'rb').read()
  parts = parse(data[TABLE_OFFSET:TABLE_OFFSET + TABLE_SIZE])
  if not parts or data[0] != 0xE9:
    sys.exit('%s is not a full ESP32 flash image (no bootloader/partition table)' % a.image)
  if any(p[1] == APP and p[2] in (0x10, 0x11) for p in parts):
    sys.exit('%s already has OTA slots' % a.image)
  apps = [p for p in parts if p[1] == APP]
  if not apps or apps[0][3] != APP_OFFSET:
    sys.exit('unexpected partition layout: %r' % parts)

  app = data[APP_OFFSET:]
  if app[0] != 0xE9 or app[12] | app[13] << 8 != 5 or app[32:36] != b'\x32\x54\xcd\xab':
    sys.exit('no ESP32-C3 app image at 0x%x' % APP_OFFSET)
  app = app[:app_length(app)]

  slot = a.slot_kb * 1024
  flash = a.flash_mb * 1024 * 1024
  if slot % 0x10000:
    sys.exit('--slot-kb must be a multiple of 64')
  if len(app) > slot:
    sys.exit('app is %d bytes, larger than the %d-byte slot; raise --slot-kb' % (len(app), slot))
  vfs = flash - (APP_OFFSET + 2 * slot)
  if vfs < 128 * 1024:
    sys.exit('only %d KB left for the filesystem; lower --slot-kb' % (vfs // 1024))

  new = table([
    entry('nvs', DATA, 0x02, 0x9000, 0x4000),
    entry('otadata', DATA, 0x00, 0xD000, 0x2000),
    entry('phy_init', DATA, 0x01, 0xF000, 0x1000),
    entry('ota_0', APP, 0x10, APP_OFFSET, slot),
    entry('ota_1', APP, 0x11, APP_OFFSET + slot, slot),
  ])
  out = data[:TABLE_OFFSET] + new + data[TABLE_OFFSET + TABLE_SIZE:]

  base = os.path.splitext(a.image)[0]
  ota_path, app_path = base + '-ota.bin', base + '-app.bin'
  with open(ota_path, 'wb') as f:
    f.write(out)
  with open(app_path, 'wb') as f:
    f.write(app)

  print('App: %d bytes in a %d KB slot (%d KB spare)' % (len(app), slot // 1024, (slot - len(app)) // 1024))
  print('Filesystem (vfs): %d KB' % (vfs // 1024))
  print()
  print('USB image (flash once at 0x0): %s' % os.path.abspath(ota_path))
  print('OTA app image (web page):      %s' % os.path.abspath(app_path))
  print()
  print('Flash with (this erases the car\'s files; redeploy afterwards):')
  print('  esptool --chip esp32c3 --port PORT erase_flash')
  print('  esptool --chip esp32c3 --port PORT write_flash 0 %s' % ota_path)
  print('  ./scripts/deploy-car.sh PORT')


if __name__ == '__main__':
  main()
