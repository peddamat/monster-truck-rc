# Hardware notes

## Car receiver board: QC-178RX.2.4G

- PCB markings: `QC-178RX` (top), `QC-178RX.2.4G` (bottom), date code `2025.02.18`.
- FCC ID XHT-7807-01: "Toy RC Flip Stunt Bounce Blitz", model 7807-01, Guangdong Yinrun Industry Co., 2407–2477 MHz.
- Original power: 8×AA (about 12 V nominal, up to 12.8 V fresh). Now 2S LiPo (8.4 V full, about 8.0 V measured).

### Parts

| Ref | Part | Notes |
|---|---|---|
| U1 | SOP-16, unmarked 2.4 GHz SoC (radio + MCU) | 16 MHz crystal (X). Layout matches the HF2404 / XL240x family: ANT pin 1, crystal pins 14–15, GND pin 16. Disconnected from the drivers in this mod. |
| U2, U3 | DA7886, SOP-8 | Single brushed-DC H-bridge each; treated as an RZ7886/RZ7889 clone. |
| Q1 | SOT-23 | Probably part of U1's supply. |
| R6, R7 | R100 (0.1 Ω) | Probably current-sense or crude fuse resistors in the driver path. |
| R9, R11 | 5.6 MΩ, 2 MΩ | Likely battery-sense divider for U1. |
| C10 | — | U1 supply decoupling; measures 3.3 V from V−. |
| ANT | Wire | Quarter-wave 2.4 GHz antenna for U1 (unused now). |

### Pads

| Pad | Meaning |
|---|---|
| V+ / V− | Battery in (via the slide switch in the negative lead) |
| LF / LB | Left motor forward / back (DA7886 FO / BO) |
| RF / RB | Right motor forward / back |
| L1−, L2−, L+ | Light outputs (low-side switched, common +) |
| WK, GND2 | Unidentified feature output |

## DA7886 motor driver

The pinout assumed from the RZ7886/RZ7889 datasheets matches what was measured on the board:

| Pin | Name | Function |
|---|---|---|
| 1 | BI | Backward (reverse) input |
| 2 | FI | Forward input |
| 3 | GND | V− |
| 4 | VCC | V+ (pack voltage) |
| 5, 6 | FO | Forward output (to motor) |
| 7, 8 | BO | Backward output (to motor) |

Truth table:

| FI | BI | Result |
|---|---|---|
| H | L | Forward |
| L | H | Reverse |
| H | H | Brake |
| L | L | Coast (outputs off) |

The inputs accept 3.3 V logic. `rccar.py` uses drive/coast PWM: one input PWMs while the other stays low.

**Pins 5–8 are motor outputs at full pack voltage. Never connect them to the ESP32.**

## ESP32-C3 SuperMini

| GPIO | Use |
|---|---|
| 5 | Right FI |
| 6 | Right BI |
| 7 | Left FI |
| 8 | Onboard blue LED (active low); status |
| 9 | Left BI. Also the BOOT button and a strapping pin. |
| 18/19 | Native USB (REPL); don't use |

### GPIO9 caveat

GPIO9 decides the boot mode at reset: high runs the firmware, low enters the serial bootloader. Because the left reverse input is on GPIO9:

- Do **not** add a pull-down resistor on GPIO9.
- If the DA7886 BI input, or anything else on that line, pulls GPIO9 low at power-up, the board won't start on battery.
- Pressing the BOOT button while driving pulls the left reverse line low (harmless).

If boot problems appear, move left BI to a free non-strapping GPIO (GPIO4 or GPIO10, for example) and update `L_REV` in `rccar.py`. Avoid GPIO2, 8 and 9 (strapping pins) and GPIO18/19 (USB).

## Power

- 2S LiPo → slide switch → board V+/V− → DA7886 VCC.
- Buck converter, 2S → 5 V → SuperMini 5V pin. The SuperMini's onboard LDO makes 3.3 V.
- **Shared ground** between the SuperMini and board V− is required.
- Don't power the SuperMini from the board's 3.3 V rail (C10): it's sized for U1, not for Wi-Fi transmit peaks.
- Disconnect the buck output from the 5V pin while USB is plugged in, so the two supplies don't fight.
- The SuperMini only sees 5 V from the buck, so the battery monitor needs its own divider (below). Without it there is no LiPo low-voltage cutoff; use a 2S LiPo alarm on the balance lead.

### Battery monitor (optional)

```
pack + (after the switch) ──[ 100 kΩ ]──┬──[ 33 kΩ ]── GND
                                        └── ADC GPIO (0, 1, 3 or 4)
```

- Ratio (100 + 33) / 33 ≈ 4.03, so 8.4 V → 2.08 V at the pin, inside the C3 ADC's ~2.5 V range. Add 100 nF from the ADC pin to GND to smooth motor noise.
- Set `BATT_PIN` to the GPIO on the web page's **Battery** tab (or in the settings block), then use **Calibrate** with a multimeter reading to correct `BATT_DIV_X1000`.
- Use GPIO 0, 1, 3 or 4 (ADC1). GPIO2 is a strapping pin and GPIO5 is a motor output.
- The divider draws about 60 µA, so unplug the pack for storage.
- Readings below 1 V are ignored, so running on USB without a pack doesn't trigger the cutoff.

## Measurements

| Point | Value |
|---|---|
| V+ to V− (switch on) | 8.0 V |
| C10 to V− | 3.3 V |
| Across the open slide switch | 7.41 V |
