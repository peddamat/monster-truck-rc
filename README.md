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
| `car/main.py` | Launches `rccar.py` at boot | SuperMini |
| `controller/tx.py` | ESP-NOW transmitter (rotorman), contains the car's MAC | CyberBrick remote Core |
| `controller/boot.py` | Launches `tx.py` at boot | CyberBrick remote Core |
| `docs/hardware.md` | Car board teardown, DA7886 pinout, wiring, power | — |
| `docs/protocol.md` | ESP-NOW packet format and channel map | — |
| `scripts/deploy-car.sh` | Upload car files with `mpremote` | your computer |
| `scripts/deploy-controller.sh` | Upload controller files with `mpremote` | your computer |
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
2. Upload the car files:
   ```sh
   ./scripts/deploy-car.sh /dev/ttyACM0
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

## Tuning (`car/rccar.py` settings block)

| Setting | Default | Purpose |
|---|---|---|
| `THROTTLE_IDX` | 2 | Packet field for throttle: 2 = left stick vertical, 5 = right stick vertical |
| `STEER_IDX` | 4 | Packet field for steering: 4 = right stick horizontal, 1 = left stick horizontal |
| `INVERT_THROTTLE` | False | Stick up drives backwards |
| `INVERT_STEER` | False | Steering mirrored |
| `INVERT_LEFT` / `INVERT_RIGHT` | False | One side runs backwards |
| `STEER_PCT` | 100 | Steering authority in percent |
| `DEADZONE` | 100 | ADC counts around centre treated as zero |
| `PWM_FREQ` | 1000 | Motor PWM frequency in Hz |
| `WIFI_CHANNEL` | 1 | Must match `tx.py` |
| `DEBUG` | True | Prints raw and mixed stick values about 4 times a second |

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| LED fast blink | No packets: wrong MAC in `tx.py`, Wi-Fi channel mismatch, or remote not running `tx.py` |
| LED solid | Packets arrive but fail parsing (wrong receiver script or packet format) |
| LED off, no REPL output | Script crashed or `main.py` missing; check the REPL over USB |
| Nothing works while Thonny is connected | Thonny interrupts `main.py` on connect; use **Run (F5)** to run `rccar.py` |
| A GPIO goes high but the motor doesn't move | U1 trace still connected to that driver input |
| Board won't boot on battery, works on USB | Something pulling GPIO9 low at reset, or buck converter brownout during Wi-Fi start |
| Motors creep with sticks centred | Raise `DEADZONE`, or power-cycle the car with sticks centred |

## Credits and license

The ESP-NOW transmitter and the receiver structure come from Risto Koiva's (rotorman) projects:

- [rotorman/CyberBrick_Controller_Core](https://github.com/rotorman/CyberBrick_Controller_Core) (`espnowdemo` branch, `src/community/app_espnow`)
- [rotorman/CyberBrick_ESPNOW](https://github.com/rotorman/CyberBrick_ESPNOW)

Both are GPL-3.0, so this project is GPL-3.0 as well (see `LICENSE`).
