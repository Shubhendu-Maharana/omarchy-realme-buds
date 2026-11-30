# omarchy-realme-buds

An [Omarchy](https://omarchy.org/) shell bar widget plugin to monitor and control **realme Buds Air 5** (and compatible OPOv1 realme/OPPO/OnePlus earbuds) natively over Bluetooth RFCOMM on Linux.

## Features

- **Per-Bud Battery Percentages**: Shows Left and Right earbud percentages in the top bar (e.g. `L90 R80%`) plus Left, Right, and Charging Case cards with charging and in-ear/out/in-case wear indicators in the popup.
- **Noise Control (ANC)**: Switch between **Off**, **ANC** (`Smart`, `Deep`, `Medium`, `Light`), and **Transparency**.
- **Equalizer & BassWave**: Switch built-in EQ presets (`Balance`, `Bass+`, `Vocals`, `Clear`) and toggle/adjust **BassWave** (`-5` to `+5`).
- **Audio & Device Toggles**:
  - Low Latency (Game Mode)
  - Wind Noise Reduction
  - In-Ear Wear Detection (Auto Play/Pause)
  - Vocal Enhancement
  - Dual Connection
- **Find My Earbuds**: Ring / stop ringing the earbuds (with an in-ear safety indicator).
- **Quick Bluetooth Toggle**: Connect or disconnect directly from the panel hero switch.

> **Note on Battery Health:** The realme Buds Air 5 Bluetooth/RFCOMM firmware does not expose battery health, cycle count, or capacity (mAh) metrics—only charge percentages, charging state, and wear status.

## Requirements

- Omarchy Shell (`quickshell`)
- Python 3 with PyGObject (`python-gobject`, standard on Omarchy)
- BlueZ with paired realme Buds Air 5

## Installation

```bash
omarchy plugin add https://github.com/abhis0931/omarchy-realme-buds --enable
omarchy bar put crazy.realme-buds --before omarchy.power
```

## Bar Interactions

- **Left-click**: Open / close control panel
- **Right-click**: Cycle noise control (`Off → ANC → Transparency`) or connect when disconnected
- **Middle-click**: Refresh telemetry

## Tests

```bash
python3 -m unittest discover -s tests -v
omarchy plugin validate .
```
