# Copilot instructions

## What this repo is

MicroPython code for a toy RC car converted to ESP-NOW control:
- `car/rccar.py` runs on an **ESP32-C3 SuperMini** inside the car and drives two stock **DA7886** H-bridge motor drivers.
- `car/webui.py` + `car/index.html`: a polled HTTP server on the car's Wi-Fi AP for live settings, file OTA and MicroPython firmware OTA. `car/main.py` rolls back a file update that crashes at startup.
- `controller/tx.py` runs on a **Bambu Lab CyberBrick Core** in the CyberBrick standard remote and sends stick data.

Read `README.md`, `docs/hardware.md` and `docs/protocol.md` before changing behaviour.

## Runtime environment

- **MicroPython**, not CPython. Target v1.24+ (developed on v1.29.0, `ESP32_GENERIC_C3`).
- Available modules: `machine` (`Pin`, `PWM`, `ADC`), `network`, `espnow`, `utime`/`time`, `neopixel`, `micropython`.
- Not available: `typing`, `dataclasses`, `asyncio` features beyond `uasyncio`, f-string `=` debugging, and most of the CPython stdlib. No pip packages on the device.
- Use `utime.ticks_ms()` / `utime.ticks_diff()` for timing, never `time.time()` deltas.
- RAM is small (about 300 KB heap). Avoid building large lists or strings in the main loop; no per-packet allocations beyond what's needed.
- Files run via `exec(open('./x.py').read())` from `main.py` / `boot.py`, so module-level code is the program. Keep the main loop flat and fast.

## Hard constraints (don't break these)

1. **Failsafe**: if no valid packet arrives within 500 ms, all four motor PWM duties must be set to 0. A hardware `Timer(0)` callback enforces this even while a web request or flash write stalls the loop; keep it running whenever the motors can be driven, and keep new loop paths short anyway.
2. **Never drive both FI and BI of one driver high** unless braking is intended. Use `drive(fwd, rev, cmd)`; it always zeroes the opposite input first.
3. **Motors off at boot**: PWM objects are created with `duty_u16=0` before any radio setup.
4. **Pin rules (ESP32-C3 SuperMini)**:
   - In use: GPIO5, 6, 7, 9 (motors), GPIO8 (status LED, active low).
   - GPIO9 is a boot strapping pin (BOOT button); nothing may pull it low at reset.
   - Avoid GPIO2 and 8 (strapping), GPIO18/19 (USB), GPIO20/21 (UART0) for new outputs.
   - Free for new features: GPIO0, 1, 3, 4, 10.
5. **Packet format** is fixed by `controller/tx.py`: ASCII CSV of exactly 10 ints. If you change it, change both ends together and update `docs/protocol.md`. Reject malformed packets without crashing.
6. Wi-Fi channel must match on both ends (`WIFI_CHANNEL`, `sta.config(channel=...)`). The web AP shares the radio, so it runs on the same channel.
7. **Electrical safety**: DA7886 pins 5–8 are motor outputs at pack voltage (up to 8.4 V). Never suggest connecting them to a GPIO.
8. **Light sleep stops PWM**: before `machine.lightsleep`, call `motors_release()` (pins driven low), and `motors_init()` + `radio_reset()` after waking.

## Style

- Two-space indentation (matches the upstream rotorman code).
- Keep the user-tunable settings in the `# ---- Settings` block at the top of `rccar.py`, as UPPER_CASE names with a short comment. A setting the web page should edit also needs an entry in `PARAMS` (type and range) and in the `F` array in `index.html`; `config.json` stores only values that differ from the defaults.
- Integer maths in the control path (`//`, no floats) where practical.
- Comments explain *why* (hardware behaviour, protocol quirks), not what.
- Keep the GPL-3.0 header and the upstream attribution in derived files.

## Testing

There is no automated test rig; testing is on hardware with the wheels off the ground.
- Syntax check locally: `python3 -m py_compile car/rccar.py car/webui.py car/main.py controller/tx.py`.
- Pure logic (mixing, deadzone, clamping) can be factored into functions and unit-tested in CPython by stubbing `machine`, `network` and `espnow`.
- On device: run `rccar.py` from Thonny with **Run (F5)**, or `mpremote run car/rccar.py`, and watch the `DEBUG` print.
- Deploy with `scripts/deploy-car.sh` and `scripts/deploy-controller.sh` (need `mpremote`).

## Ideas on the roadmap

- Use the remote's slider (index 3) for a speed limiter or turbo mode.
- Restore the stock headlights via a MOSFET on a free GPIO.
- Send telemetry (battery voltage) back to the remote over ESP-NOW.
