# Runs the RC car receiver after boot. Kept in main.py (not boot.py) so that
# USB/REPL comes up first and Ctrl-C in the REPL can still stop it.
#
# OTA safety net: the web page leaves an 'ota_pending' marker listing the
# files it just replaced. If rccar.py then crashes before it has run long
# enough to delete the marker, put the .bak copies back and reboot.
import os

try:
  exec(open('./rccar.py').read())
except KeyboardInterrupt:
  raise
except Exception as err:
  try:
    with open('ota_pending') as f:
      updated = f.read().split()
  except OSError:
    updated = None
  if updated is None:
    raise
  print('Updated code failed (%r); restoring:' % err, updated)
  for name in updated:
    try:
      try:
        os.rename(name + '.bak', name)
      except OSError:
        os.remove(name)
        os.rename(name + '.bak', name)
    except OSError:
      pass
  os.remove('ota_pending')
  import machine
  machine.reset()
