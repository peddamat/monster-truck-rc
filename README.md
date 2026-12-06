# RC Car ESP-NOW Conversion

A cheap 2.4 GHz toy RC car (receiver board **QC-178RX.2.4G**, FCC ID **XHT-7807-01**) converted to be driven by a **Bambu Lab CyberBrick standard remote** over **ESP-NOW**, using an **ESP32-C3 SuperMini** running MicroPython as the new receiver.

The car's original receiver chip (U1) is disconnected from the motor drivers. The SuperMini drives the car's two stock **DA7886** H-bridge drivers directly. Power comes from a 2S LiPo instead of the original 8×AA pack.

```
CyberBrick remote (Core + X12 shield, tx.py)
        │  ESP-NOW, Wi-Fi channel 1, CSV packet every 20 ms
        ▼
ESP32-C3 SuperMini (car/rccar.py)
        │  4 × PWM, 1 kHz, 3.3 V logic
        ▼
2 × DA7886 H-bridge (stock, on QC-178RX board) ──► left / right motors
```

Control is **arcade style**: one stick drives forward/back, the other steers. The car has no steering servo; it turns by driving the two sides at different speeds (differential/skid steering).

## Repository layout

| Path | What it is | Runs on |
|---|---|---|
| `car/rccar.py` | Receiver: ESP-NOW → stick mix → motor PWM | SuperMini in the car |
| `car/webui.py` | Web server: settings API, file and firmware OTA | SuperMini |
| `car/index.html` | Settings / OTA web page served by `webui.py` | your phone's browser |
| `car/main.py` | Launches `rccar.py` at boot; rolls back a bad OTA file update | SuperMini |
| `scripts/make_ota_firmware.py` | Turns the stock MicroPython image into an OTA-capable one | your computer |
| `controller/tx.py` | ESP-NOW transmitter (rotorman), contains the car's MAC | CyberBrick remote Core |
| `controller/boot.py` | Launches `tx.py` at boot | CyberBrick remote Core |
| `docs/hardware.md` | Car board teardown, DA7886 pinout, wiring, power | — |
| `docs/protocol.md` | ESP-NOW packet format and channel map | — |
| `scripts/deploy-car.sh` | Upload car files with `mpremote` | your computer |
| `scripts/deploy-controller.sh` | Upload controller files with `mpremote` | your computer |
| `scripts/mpremote.sh` | Finds `mpremote` (or `python -m mpremote`) for the deploy scripts | your computer |
| `.github/copilot-instructions.md` | Context and rules for GitHub Copilot | — |

## Hardware

- Toy RC car with QC-178RX.2.4G receiver board (two DA7886 drivers, U1 2.4 GHz SoC).
- ESP32-C3 SuperMini (MicroPython **1.24 or newer**; developed on v1.29.0).
- Bambu Lab CyberBrick standard remote (CyberBrick Core + X12 transmitter shield).
- 2S LiPo (7.4 V nominal, 8.4 V full) replacing 8×AA.
- Buck converter, 2S → 5 V, feeding the SuperMini's 5V pin.

### Wiring (as built)

| SuperMini | DA7886 | Function |
|---|---|---|
| GPIO5 | right driver pin 2 (FI) | right forward |
| GPIO6 | right driver pin 1 (BI) | right reverse |
| GPIO7 | left driver pin 2 (FI) | left forward |
| GPIO9 | left driver pin 1 (BI) | left reverse |
| GND | board V− | common ground |

U1's traces to all four driver inputs must be cut, otherwise U1 fights the SuperMini.

> **GPIO9 is the ESP32-C3 BOOT strapping pin.** If it is held low at reset, the chip enters the serial bootloader instead of running MicroPython. Do not put a pull-down on GPIO9. See `docs/hardware.md`.

## Setup

### Car (SuperMini)

1. Flash MicroPython **ESP32_GENERIC_C3** (1.24+), for example with Thonny (*Tools → Options → Interpreter → Install or update MicroPython*) or:
   ```sh
   esptool --chip esp32c3 --port /dev/ttyACM0 erase_flash
   esptool --chip esp32c3 --port /dev/ttyACM0 write_flash 0 ESP32_GENERIC_C3-<version>.bin
   ```
2. Install `mpremote` (`python -m pip install --user mpremote`; on Windows `py -m pip install --user mpremote`) and upload the car files. The deploy scripts fall back to `python -m mpremote` if the `mpremote` command isn't on PATH.
   ```sh
   ./scripts/deploy-car.sh /dev/ttyACM0     # Windows / Git Bash: COM30 etc.
   ```
3. Read the MAC from the REPL: `MAC address of the receiver: xx:xx:xx:xx:xx:xx`.

> If the buck converter feeds the SuperMini's 5V pin, disconnect it (keep GND) while USB is plugged in.

### Controller (CyberBrick remote)

1. Put the car's MAC into `receiver1_mac`, `receiver2_mac` and `receiver3_mac` in `controller/tx.py`, written as bytes:
   `98:c3:77:8f:71:8c` → `b'\x98\xc3\x77\x8f\x71\x8c'`.
   The 3-way switch selects the slot; using the same MAC in all three means the switch position doesn't matter.
2. Back up the remote's original `boot.py` first if you haven't already, then upload:
   ```sh
   ./scripts/deploy-controller.sh /dev/ttyACM0
   ```

### Drive

1. Power the remote (violet breathing LED).
2. Power the car with **both sticks centred**. The receiver learns the stick centres from the first packet.
3. SuperMini blue LED: **slow blink** = linked, **fast blink** = failsafe (no packets for 500 ms, motors off).

## Web interface

The car runs its own Wi-Fi access point on the ESP-NOW channel, so the remote keeps working while a phone is connected.

1. Join Wi-Fi **`monster-truck`** (password **`monstertruck`**; change `WEB_PASSWORD` before you rely on it).
2. Open **http://192.168.4.1**.

| Tab | What it does |
|---|---|
| Status | Live throttle/steer/motor bars, link, signal, battery, raw packet fields, re-learn stick centres |
| Drive | Every drive setting below; sliders apply live while you watch the car |
| Power | CPU clock, TX power, LED, idle sleep, AP timeout |
| Battery | Divider pin/ratio, warn and cutoff voltages, one-step voltage calibration |
| Wi-Fi | SSID, password, channel, start-at-boot (applied only on **Save**, after a confirmation) |
| Updates | Firmware OTA, car-software upload with rollback, file list, settings export/import/reset, reboot |

Changes apply live; **Save to car** writes them to `config.json`, which overrides the settings block at boot. Only values that differ from the defaults are stored, so deleting `config.json` restores the defaults.

The AP turns itself off after `WEB_TIMEOUT_S` with no phone connected. **Hold the remote's button for 3 s** to turn it back on (or off). Motors are stopped by a hardware-timer failsafe even if a web request stalls the main loop.

If `index.html` is missing or broken, `webui.py` serves a small built-in recovery page that can still upload files and firmware.

## OTA updates

### Car software (`rccar.py`, `webui.py`, `main.py`, `index.html`)

Upload the file on **Updates → Car software**. Python files are compile-checked on the car before they replace anything; the old copy is kept as `<name>.bak`. If the new code crashes within 15 s of the reboot, `main.py` restores the `.bak` files and reboots. A **Restore .bak** button is also shown next to each file.

### MicroPython firmware

The stock `ESP32_GENERIC_C3` image has a single app partition, so it cannot update itself. Do this **once over USB**:

```sh
python scripts/make_ota_firmware.py firmware/ESP32_GENERIC_C3-<version>.bin
# writes firmware/ESP32_GENERIC_C3-<version>-ota.bin  (full image, two 1792 KB app slots, 448 KB filesystem)
#    and firmware/ESP32_GENERIC_C3-<version>-app.bin  (app only, for OTA)
esptool --chip esp32c3 --port /dev/ttyACM0 erase_flash
esptool --chip esp32c3 --port /dev/ttyACM0 write_flash 0 firmware/ESP32_GENERIC_C3-<version>-ota.bin
./scripts/deploy-car.sh /dev/ttyACM0
```

After that, upload firmware on **Updates → Firmware**: either the `.app-bin` from micropython.org or a `-app.bin` from the script. Full images (`.bin` starting with the bootloader) and other chips are rejected. The car writes the spare slot, verifies it, switches to it and reboots. The other slot keeps the old firmware: **Boot other slot** goes back to it. The stock bootloader has no automatic rollback, so keep USB access as a last resort.

## Battery saving

- CPU runs at 80 MHz (`CPU_MHZ`), which is plenty for ESP-NOW and the web page.
- The access point turns off after `WEB_TIMEOUT_S` with no phone connected.
- With no remote for `IDLE_SLEEP_S`, the car alternates `SLEEP_MS` of light sleep with `LISTEN_MS` of listening. The remote wakes it within about `SLEEP_MS`. Idle sleep is skipped while the AP is on. Set `IDLE_SLEEP_S = 0` while developing over USB, because light sleep drops the USB serial link.
- `MAX_PCT` and `RAMP_MS` reduce current peaks; `LED_ENABLE = False` saves a few mA.
- With a battery divider fitted (see `docs/hardware.md`), top speed drops to `LOW_BATT_PCT` below `BATT_WARN_MV`. Below `BATT_CUTOFF_MV` for 5 s, the motors stop and the car sleeps until power-cycled, to protect the LiPo. The buck converter and the drivers still draw a little, so unplug the pack after use.

## Tuning (`car/rccar.py` settings block, or the web page)

| Setting | Default | Purpose |
|---|---|---|
| `THROTTLE_IDX` | 2 | Packet field for throttle: 2 = left stick vertical, 5 = right stick vertical |
| `STEER_IDX` | 4 | Packet field for steering: 4 = right stick horizontal, 1 = left stick horizontal |
| `INVERT_THROTTLE` | False | Stick up drives backwards |
| `INVERT_STEER` | False | Steering mirrored |
| `INVERT_LEFT` / `INVERT_RIGHT` | False | One side runs backwards |
| `STEER_PCT` | 100 | Steering authority in percent |
| `MAX_PCT` | 100 | Top-speed limit for both sides in percent |
| `RAMP_MS` | 0 | Time from stop to full power in ms (acceleration only); 0 = off |
| `DEADZONE` | 100 | ADC counts around centre treated as zero |
| `PWM_FREQ` | 1000 | Motor PWM frequency in Hz |
| `WIFI_CHANNEL` | 1 | Must match `tx.py`; the AP uses it too |
| `DEBUG` | True | Prints raw and mixed stick values about 4 times a second |
| `WEB_AT_BOOT` | True | Start the access point at power-up |
| `WEB_SSID` / `WEB_PASSWORD` | `monster-truck` / `monstertruck` | Access point name and WPA2 password (8–63 characters) |
| `WEB_TIMEOUT_S` | 300 | AP off after this long with no phone; 0 = never |
| `CPU_MHZ` | 80 | 80 or 160 |
| `WIFI_TXPOWER` | 20 | dBm. `tx.py` waits for the car's ACKs, so lowering this can cost range |
| `LED_ENABLE` | True | Status LED blinking |
| `IDLE_SLEEP_S` | 120 | No remote for this long → light-sleep duty cycle; 0 = off |
| `SLEEP_MS` / `LISTEN_MS` | 3000 / 1000 | Sleep and listen times per idle cycle |
| `BATT_PIN` | −1 | Battery divider ADC pin (GPIO 0, 1, 3 or 4); −1 = no monitor |
| `BATT_DIV_X1000` | 4030 | Divider ratio × 1000; use **Calibrate** on the Battery tab |
| `BATT_CELLS` | 2 | LiPo cell count (for the percentage display) |
| `BATT_WARN_MV` / `LOW_BATT_PCT` | 7000 / 50 | Below this pack voltage, top speed is limited to this percent |
| `BATT_CUTOFF_MV` | 6400 | Below this for 5 s: motors off, sleep until power-cycled |

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| LED fast blink | No packets: wrong MAC in `tx.py`, Wi-Fi channel mismatch, or remote not running `tx.py` |
| LED solid | Packets arrive but fail parsing (wrong receiver script or packet format) |
| LED off, no REPL output | Script crashed or `main.py` missing; check the REPL over USB |
| Nothing works while Thonny is connected | Thonny interrupts `main.py` on connect; use **Run (F5)** to run `rccar.py` |
| A GPIO goes high but the motor doesn't move | U1 trace still connected to that driver input |
| Board won't boot on battery, works on USB | Something pulling GPIO9 low at reset, or buck converter brownout during Wi-Fi start |
| Motors creep with sticks centred | Raise `DEADZONE`, or use **Re-learn stick centres** on the web page |
| No `monster-truck` network | AP timed out: hold the remote button 3 s, or power-cycle the car |
| USB serial drops after a couple of minutes | Idle light sleep: set `IDLE_SLEEP_S = 0` while on USB |
| Car won't drive, LED gives a short flash every 10 s | Battery cutoff: charge the pack and power-cycle |
| Firmware upload says "no OTA partitions" | Flash the `-ota.bin` once over USB (see OTA updates) |
| Bad settings saved | Delete `config.json` (`mpremote fs rm :config.json`) or use **Reset all to defaults** |

## Credits and license

The ESP-NOW transmitter and the receiver structure come from Risto Koiva's (rotorman) projects:

- [rotorman/CyberBrick_Controller_Core](https://github.com/rotorman/CyberBrick_Controller_Core) (`espnowdemo` branch, `src/community/app_espnow`)
- [rotorman/CyberBrick_ESPNOW](https://github.com/rotorman/CyberBrick_ESPNOW)

Both are GPL-3.0, so this project is GPL-3.0 as well (see `LICENSE`).
