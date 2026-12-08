# Realme Buds Control

An [Omarchy](https://omarchy.org/) shell bar widget plugin (`io.github.shubhendu-maharana.realme-buds-control`) to monitor and control **realme Buds Air 5** (and compatible OPOv1 realme/OPPO/OnePlus earbuds) natively over Bluetooth RFCOMM on Linux.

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
- **Find My Earbuds**: Ring your earbuds after the plugin confirms both are out of your ears. If it needs a fresh wear reading, wait a moment and try again.
- **Quick Bluetooth Toggle**: Connect or disconnect directly from the panel hero switch.

> **Note on Battery Health:** The realme Buds Air 5 Bluetooth/RFCOMM firmware does not expose battery health, cycle count, or capacity (mAh) metrics—only charge percentages, charging state, and wear status.

## External Dependencies

- Omarchy Shell (`quickshell`)
- `python3` with PyGObject (`python-gobject`, preinstalled on Omarchy)
- `bluez` (system Bluetooth stack, with your earbuds paired)

## Installation

```bash
omarchy plugin add https://github.com/Shubhendu-Maharana/omarchy-realme-buds --enable
omarchy bar put io.github.shubhendu-maharana.realme-buds-control --before omarchy.power
```

## Removal

```bash
omarchy plugin disable io.github.shubhendu-maharana.realme-buds-control
omarchy plugin remove io.github.shubhendu-maharana.realme-buds-control
```

## Bar Interactions

- **Left-click**: Open / close control panel
- **Right-click**: Cycle noise control (`Off → ANC → Transparency`) or connect when disconnected
- **Middle-click**: Refresh telemetry

## License

MIT — see [LICENSE](LICENSE).

## Tests

```bash
python3 -m unittest discover -s tests -v
omarchy plugin validate .
```
