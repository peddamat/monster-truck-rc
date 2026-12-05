# ESP-NOW link

## Radio

- ESP-NOW, unencrypted, unicast to the car's MAC.
- Wi-Fi channel **1** on both ends (`sta.config(channel=1)` in `tx.py`, `WIFI_CHANNEL` in `rccar.py`).
- The transmitter sends every 20 ms (50 Hz).
- Receiver failsafe: if nothing arrives for 500 ms (`e.recv(500)` returns `None`), all motor outputs go to 0 and the radio is reset.

## Packet format

ASCII text, 10 comma-separated integers, no terminator. Built in `controller/tx.py`:

```python
message = f"{l1},{l2},{l3},{r1},{r2},{r3},{k1},{k2},{k3},{k4}"
```

Example: `4095,2010,2013,1873,2010,2042,1,1,1,1`

| Index | Source | Control on standard remote | Range |
|---|---|---|---|
| 0 | L1 (GPIO0 ADC) | 3-way switch (selects receiver slot) | 0–4095 |
| 1 | L2 (GPIO1 ADC) | Left stick horizontal | 0–4095 |
| 2 | L3 (GPIO2 ADC) | Left stick vertical | 0–4095 |
| 3 | R1 (GPIO3 ADC) | Slider | 0–4095 |
| 4 | R2 (GPIO4 ADC) | Right stick horizontal | 0–4095 |
| 5 | R3 (GPIO5 ADC) | Right stick vertical | 0–4095 |
| 6 | K1 (GPIO6) | Button | 0 = pressed |
| 7 | K2 (GPIO7) | Unused | 0/1 |
| 8 | K3 (GPIO21) | Unused | 0/1 |
| 9 | K4 (GPIO20) | Unused | 0/1 |

Stick centres are about 2010–2050 and vary per remote. `rccar.py` learns them from the first valid packet, falling back to 2047 if the reading is outside 1500–2600. On this remote, stick **up reads lower** than centre.

## Receiver slot selection

`tx.py` sends to one of three MACs depending on the 3-way switch (index 0):

| L1 value | Switch | Target |
|---|---|---|
| < 1365 | right | `receiver1_mac` |
| 1365–2729 | middle | `receiver2_mac` |
| ≥ 2730 | left | `receiver3_mac` |

## Mixing in `rccar.py`

```
throttle = centre_thr   - v[THROTTLE_IDX]                    # + = forward
steer    = (centre_steer - v[STEER_IDX]) * STEER_PCT / 100
left     = clamp(throttle + steer)                           # ±2048
right    = clamp(throttle - steer)
duty     = |cmd| * 65535 / 2048   (0 inside ±DEADZONE)
```

A positive command drives FI with PWM and holds BI low; a negative command does the reverse.

## Compatibility

This packet format is **not** compatible with:
- Bambu's stock CyberBrick firmware (closed `rc_module` protocol).
- rotorman's EdgeTX/ExpressLRS transmitter (`CyberBrick_ESPNOW/transmitterFW`), which sends 64-byte binary CRSF channel data (32 × uint16, centre 992).
