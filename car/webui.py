"""
Web interface for the RC car receiver (rccar.py): a tiny single-connection
HTTP server polled from the receiver's main loop, serving index.html and a
JSON API for live tuning, telemetry and over-the-air (OTA) updates.

Part of monster-truck-rc. License GPL-3.0:
https://www.gnu.org/licenses/gpl-3.0.html

API
  GET  /                     index.html (built-in recovery page if missing)
  GET  /update               built-in recovery/upload page
  GET  /api/status           telemetry
  GET  /api/config           settings, defaults and validation rules
  POST /api/config           {"values": {...}, "save": bool}
  POST /api/config/reset     back to the defaults in rccar.py
  POST /api/recenter         re-learn stick centres from the next packet
  POST /api/reboot
  GET  /api/files            files on the device
  POST /api/ota/file?name=N  raw body = new file (rccar.py, webui.py, ...)
  POST /api/ota/restore?name=N   put N.bak back
  POST /api/ota/firmware     raw body = MicroPython app image (.app-bin)
  POST /api/ota/boot-other   boot the other firmware slot
"""

import socket
import json
import os
import gc
import machine
import utime
import hashlib
import binascii

try:
  import esp32
except ImportError:
  esp32 = None

PAGE = 'index.html'
UPDATABLE = ('rccar.py', 'webui.py', 'main.py', 'index.html')
OTA_MARKER = 'ota_pending'
MAX_BODY = 4096          # JSON requests
MAX_FILE = 96 * 1024     # script/page uploads
BLOCK = 4096             # flash erase block
C3_CHIP_ID = 5           # esp_image_header_t.chip_id for ESP32-C3
APP_DESC_MAGIC = b'\x32\x54\xcd\xab'   # esp_app_desc_t.magic_word at offset 32
REASONS = {200: 'OK', 400: 'Bad Request', 404: 'Not Found',
           413: 'Payload Too Large', 500: 'Internal Server Error'}

RECOVERY = b"""<!doctype html><meta name=viewport content="width=device-width">
<title>RC car recovery</title><h3>RC car: upload</h3>
<p><a href="/">Main page</a></p>
<p>File (rccar.py, webui.py, main.py, index.html):<br>
<input type=file id=f> <button onclick="up('/api/ota/file?name='+f.files[0].name)">Upload file</button></p>
<p>Firmware app image (.app-bin):<br>
<input type=file id=g> <button onclick="up('/api/ota/firmware',g)">Flash firmware</button></p>
<p><button onclick="up('/api/reboot')">Reboot</button></p><pre id=o></pre>
<script>function up(u,el){el=el||f;var x=new XMLHttpRequest();x.open('POST',u);
x.upload.onprogress=function(e){o.textContent=Math.round(e.loaded*100/e.total)+'%'};
x.onload=function(){o.textContent=x.responseText};
x.onerror=function(){o.textContent='failed'};x.send(el.files[0]||'')}</script>"""


def exists(name):
  try:
    os.stat(name)
    return True
  except OSError:
    return False


def replace_file(src, dst):
  try:
    os.rename(src, dst)
  except OSError:
    os.remove(dst)
    os.rename(src, dst)


def cstr(b):
  return bytes(b).split(b'\0')[0].decode()


class Server:
  def __init__(self, api, port=80):
    # api: callbacks into rccar.py (status, get_config, set_config,
    # reset_config, recenter, stop)
    self.api = api
    self.port = port
    self.sock = None
    self.reset_at = None
    self.fw = self.fw_info()

  def start(self):
    if self.sock:
      return
    s = socket.socket()
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(('0.0.0.0', self.port))
    s.listen(2)
    s.setblocking(False)
    self.sock = s

  def stop(self):
    if self.sock:
      self.sock.close()
      self.sock = None

  def poll(self):
    # Handles at most one request; returns True if it did anything.
    if self.reset_at is not None and utime.ticks_diff(utime.ticks_ms(), self.reset_at) >= 0:
      self.api['stop']()
      machine.reset()
    if not self.sock:
      return False
    try:
      c, _ = self.sock.accept()
    except OSError:
      return False
    try:
      c.settimeout(3)
      self.handle(c)
    except Exception as err:
      print('web:', repr(err))
    finally:
      c.close()
      gc.collect()
    return True

  # ---- HTTP plumbing ----------------------------------------------------------
  def head(self, c, code, ctype, length):
    c.write('HTTP/1.0 %d %s\r\nContent-Type: %s\r\nContent-Length: %d\r\n'
            'Cache-Control: no-store\r\nConnection: close\r\n\r\n'
            % (code, REASONS.get(code, ''), ctype, length))

  def send(self, c, code, body, ctype='application/json'):
    if isinstance(body, str):
      body = body.encode()
    self.head(c, code, ctype, len(body))
    c.write(body)

  def reply(self, c, obj, code=200):
    self.send(c, code, json.dumps(obj))

  def send_file(self, c, name, ctype):
    self.head(c, 200, ctype, os.stat(name)[6])
    buf = bytearray(1024)
    with open(name, 'rb') as f:
      while True:
        n = f.readinto(buf)
        if not n:
          break
        c.write(memoryview(buf)[:n])

  def read_json(self, c, length):
    if length > MAX_BODY:
      raise ValueError('request too large')
    if not length:
      return {}
    body = c.read(length)
    if len(body) != length:
      raise ValueError('request truncated')
    return json.loads(body)

  def handle(self, c):
    line = c.readline()
    if not line:
      return
    parts = line.decode().split(' ')
    if len(parts) < 2:
      return
    method = parts[0]
    path, _, query = parts[1].partition('?')
    length = 0
    for _ in range(40):
      h = c.readline()
      if not h or h == b'\r\n':
        break
      h = h.decode().lower()
      if h.startswith('content-length:'):
        length = int(h[15:])
      elif h.startswith('expect:') and '100-continue' in h:
        c.write(b'HTTP/1.1 100 Continue\r\n\r\n')   # curl, large uploads
    args = {}
    for kv in query.split('&'):
      k, _, v = kv.partition('=')
      if k:
        args[k] = v
    try:
      self.route(c, method, path, args, length)
    except ValueError as err:
      self.reply(c, {'error': str(err)}, 400)
    except OSError as err:
      self.reply(c, {'error': 'I/O error: %s' % err}, 500)

  def route(self, c, method, path, args, length):
    api = self.api
    if method == 'GET':
      if path in ('/', '/index.html'):
        if exists(PAGE):
          self.send_file(c, PAGE, 'text/html; charset=utf-8')
        else:
          self.send(c, 200, RECOVERY, 'text/html')
      elif path == '/update':
        self.send(c, 200, RECOVERY, 'text/html')
      elif path == '/api/status':
        st = api['status']()
        st['fw'] = self.fw
        self.reply(c, st)
      elif path == '/api/config':
        self.reply(c, api['get_config']())
      elif path == '/api/files':
        self.reply(c, self.files())
      else:
        self.send(c, 404, 'not found', 'text/plain')
      return

    if method != 'POST':
      self.send(c, 404, 'not found', 'text/plain')
      return
    if path == '/api/config':
      req = self.read_json(c, length)
      self.reply(c, api['set_config'](req.get('values', {}), bool(req.get('save'))))
    elif path == '/api/config/reset':
      self.reply(c, api['reset_config']())
    elif path == '/api/recenter':
      api['recenter']()
      self.reply(c, {'ok': True})
    elif path == '/api/reboot':
      self.schedule_reset()
      self.reply(c, {'ok': True, 'msg': 'rebooting'})
    elif path == '/api/ota/file':
      self.reply(c, self.ota_file(c, args.get('name', ''), length))
    elif path == '/api/ota/restore':
      self.reply(c, self.ota_restore(args.get('name', '')))
    elif path == '/api/ota/firmware':
      self.reply(c, self.ota_firmware(c, length))
    elif path == '/api/ota/boot-other':
      self.reply(c, self.boot_other())
    else:
      self.send(c, 404, 'not found', 'text/plain')

  def schedule_reset(self, ms=1000):
    self.api['stop']()
    self.reset_at = utime.ticks_add(utime.ticks_ms(), ms)

  # ---- Files -------------------------------------------------------------------
  def files(self):
    out = []
    for name in sorted(os.listdir()):
      st = os.stat(name)
      if st[0] & 0x4000:
        continue
      out.append({'name': name, 'size': st[6],
                  'updatable': name in UPDATABLE,
                  'backup': exists(name + '.bak')})
    fs = os.statvfs('/')
    return {'files': out, 'free': fs[0] * fs[3], 'total': fs[0] * fs[2],
            'pending': exists(OTA_MARKER)}

  def mark_pending(self, name):
    # main.py restores the .bak files listed here if rccar.py then crashes;
    # rccar.py deletes the marker once it has run for a while.
    names = []
    try:
      with open(OTA_MARKER) as f:
        names = f.read().split()
    except OSError:
      pass
    if name not in names:
      names.append(name)
    with open(OTA_MARKER, 'w') as f:
      f.write('\n'.join(names))

  def ota_file(self, c, name, length):
    if name not in UPDATABLE:
      raise ValueError('only these files can be updated: ' + ', '.join(UPDATABLE))
    if not 0 < length <= MAX_FILE:
      raise ValueError('file must be 1..%d bytes' % MAX_FILE)
    self.api['stop']()
    tmp = name + '.new'
    buf = bytearray(1024)
    mv = memoryview(buf)
    h = hashlib.sha256()
    left = length
    try:
      with open(tmp, 'wb') as f:
        while left:
          n = c.readinto(mv[:min(left, 1024)])
          if not n:
            raise ValueError('upload truncated')
          f.write(mv[:n])
          h.update(mv[:n])
          left -= n
      warn = None
      if name.endswith('.py'):
        warn = self.syntax_check(tmp, name)
    except Exception:
      try:
        os.remove(tmp)
      except OSError:
        pass
      raise
    if exists(name):
      replace_file(name, name + '.bak')
    os.rename(tmp, name)
    self.mark_pending(name)
    res = {'ok': True, 'name': name, 'size': length,
           'sha256': binascii.hexlify(h.digest()).decode(),
           'msg': 'Saved. Reboot to run it; the previous version is kept as %s.bak '
                  'and restored automatically if the new code crashes at startup.' % name}
    if warn:
      res['warning'] = warn
    return res

  def syntax_check(self, path, name):
    gc.collect()
    try:
      with open(path) as f:
        compile(f.read(), name, 'exec')
    except SyntaxError as err:
      raise ValueError('syntax error in %s: %s' % (name, err))
    except MemoryError:
      return 'not enough RAM to syntax-check; installed unchecked'
    finally:
      gc.collect()
    return None

  def ota_restore(self, name):
    if name not in UPDATABLE or not exists(name + '.bak'):
      raise ValueError('no backup for %s' % name)
    self.api['stop']()
    if exists(name):
      replace_file(name, name + '.new')
    os.rename(name + '.bak', name)
    if exists(name + '.new'):
      os.rename(name + '.new', name + '.bak')
    return {'ok': True, 'msg': '%s restored (the replaced copy is now %s.bak). Reboot to run it.'
            % (name, name)}

  # ---- Firmware ------------------------------------------------------------------
  def fw_info(self):
    info = {'version': os.uname().release, 'ota': False}
    if esp32 is None:
      return info
    try:
      run = esp32.Partition(esp32.Partition.RUNNING)
      info['running'] = run.info()[4]
      nxt = run.get_next_update()
      info.update(ota=True, next=nxt.info()[4], slot_size=nxt.info()[3])
    except OSError:
      pass
    return info

  def next_slot(self):
    if esp32 is None:
      raise ValueError('not running on an ESP32')
    try:
      return esp32.Partition(esp32.Partition.RUNNING).get_next_update()
    except OSError:
      raise ValueError('this firmware has no OTA partitions; flash an image made '
                       'by scripts/make_ota_firmware.py over USB once (see README)')

  def check_app(self, buf):
    if buf[0] != 0xE9:
      raise ValueError('not an ESP32 firmware image')
    chip = buf[12] | buf[13] << 8
    if chip != C3_CHIP_ID:
      raise ValueError('image is for another chip (id %d), not ESP32-C3' % chip)
    if bytes(buf[32:36]) != APP_DESC_MAGIC:
      raise ValueError('this is a full flash image (bootloader + partition table); '
                       'upload the app-only .app-bin instead')
    return {'idf': cstr(buf[144:176]), 'date': cstr(buf[128:144]),
            'time': cstr(buf[112:128])}

  def ota_firmware(self, c, length):
    part = self.next_slot()
    size = part.info()[3]
    if length < 64 * 1024:
      raise ValueError('image too small (%d bytes)' % length)
    if length > size:
      raise ValueError('image is %d bytes, OTA slot holds %d' % (length, size))
    self.api['stop']()
    c.settimeout(10)
    buf = bytearray(BLOCK)
    mv = memoryview(buf)
    h = hashlib.sha256()
    left = length
    blk = 0
    desc = None
    t0 = utime.ticks_ms()
    while left:
      n = min(left, BLOCK)
      got = 0
      while got < n:
        r = c.readinto(mv[got:n])
        if not r:
          raise ValueError('upload truncated at %d bytes' % (length - left + got))
        got += r
      if blk == 0:
        desc = self.check_app(buf)
      h.update(mv[:n])
      for i in range(n, BLOCK):
        buf[i] = 0xFF
      part.writeblocks(blk, buf)
      blk += 1
      left -= n
    try:
      # esp_ota_set_boot_partition verifies the whole image first.
      part.set_boot()
    except OSError as err:
      raise ValueError('image failed verification (%s); still running the old firmware' % err)
    self.schedule_reset(1500)
    return {'ok': True, 'slot': part.info()[4], 'size': length, 'app': desc,
            'sha256': binascii.hexlify(h.digest()).decode(),
            'seconds': utime.ticks_diff(utime.ticks_ms(), t0) // 1000,
            'msg': 'Firmware written to %s; rebooting into it.' % part.info()[4]}

  def boot_other(self):
    part = self.next_slot()
    try:
      part.set_boot()
    except OSError:
      raise ValueError('%s holds no valid firmware' % part.info()[4])
    self.schedule_reset(1000)
    return {'ok': True, 'msg': 'Rebooting into %s.' % part.info()[4]}
