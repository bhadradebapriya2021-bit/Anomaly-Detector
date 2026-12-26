# Intelligent Electricity Consumption Anomaly Detector

A local dashboard for monitoring electrical readings and identifying unusual
consumption. It combines live device telemetry, historical charts and a
state-aware Isolation Forest model for the supplied 5 V DC dataset.

## Run on Windows

From the project folder, run

```powershell
.\start.cmd
```

The launcher opens the dashboard at http://localhost:8000. Press Ctrl+C in
the terminal to stop it.

### First-time setup

Install Python 3.12, then run these commands once if you do not already have
a configured Python environment.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

The launcher uses `.venv` when available, then the workspace's portable
runtime, then system Python. The portable runtime is not included in Git.

## What it does

- **Usage** shows live power, energy and interactive charts.
- **Anomalies** lists flagged readings and lets you reset the alert list.
- **Devices** discovers USB peripherals and displays available laptop and meter telemetry.
- **DC detection** uses voltage, current and commanded operating state to score readings.
- **Digital Twin** compares measured voltage, current and power with independently configured state ranges.
- **AI Diagnostics** displays background, evidence-based investigations of flagged events.
- **Storage** keeps meter readings and alerts in a local SQLite database.

On Windows, the app automatically monitors the computer running it. Select
**This computer** in Usage to chart system working time, battery voltage
or battery discharge power when Windows exposes it. Devices shows the current readings.
Samples are collected roughly every 10 seconds and retained in SQLite for
about a day. The chart loads the latest 360 samples after a restart.

Windows cannot generally measure a USB peripheral's actual current or
wall-socket power. An external meter is required for those measurements.

## Connect hardware

### 5 V DC demonstration

1. Use an ESP32, an INA219 breakout and a small 5 V DC fan or bulb with a
   regulated, suitably rated 5 V supply. Check the breakout's shunt rating,
   polarity, I2C voltage compatibility and the load's startup current.
2. With power disconnected, connect supply positive to INA219 VIN+ and
   VIN- to load positive. Connect load negative to supply ground. Connect
   ESP32 ground to the common ground, INA219 VCC to compatible 3.3 V,
   SDA to GPIO21 and SCL to GPIO22. Adjust I2C pins for your board.
   The INA219 bus voltage is measured on the load side of the shunt.
3. Install the ESP32 board package and **Adafruit INA219** library in
   Arduino IDE. Upload `firmware/esp32_ina219/esp32_ina219.ino`.
   Check the library calibration against the actual shunt. The sketch
   uses the 2 A calibration and rejects readings above 2 A.
4. Connect the ESP32 to the laptop by USB. Close Arduino Serial Monitor,
   then run `.\start.cmd`. Pyserial discovers supported USB serial
   adapters automatically. The sketch sends `DC_ENERGY_V1` JSON at
   115200 baud once per second. No Wi-Fi setup is required.

Use low-voltage DC only for this setup. Do not connect mains to the INA219
or ESP32. The existing `firmware/esp32_meter` PZEM-004T sketch remains
available for the separate AC path and requires qualified electrical work.

### Data flow

INA219 → ESP32 USB serial → `app.py` → SQLite raw readings → dashboard.
The same ingestion function serves `POST /api/dc-readings`. A background
worker applies the Digital Twin, frozen Isolation Forest v2 and temporal
rules, then queues investigations for flagged readings. Raw readings are
visible before analysis finishes. Jobs and results survive restarts.

The laptop's Windows telemetry uses a separate endpoint and table. It
never feeds the external DC model. USB discovery does not measure
electrical consumption of arbitrary peripherals.

### Configure the Digital Twin

Open **Digital Twin**, select the detected device, and add operating
states such as standby or fan. Enter independently measured expected
voltage, current and power ranges. Mark whether the load is commanded
to run. Select the active commanded state and save. Update it whenever
the actual command changes. The system never infers the commanded state
from the measurements.

The model was trained on synthetic `standby`, `fan` and `fan_lamp`
states. Map a profile to one of these only when its operating conditions
are compatible. Leave the mapping blank for other loads. Without a
mapping, twin and temporal checks run, and ML is marked unconfigured.
Without a profile, readings are still recorded and displayed.

**AI Diagnostics** shows investigations of spikes, sustained deviations,
gradual drift, instability and unexpected shutdowns. The engine uses
bounded, deterministic evidence queries and recommendations. It has no
external LLM or equipment control. Classification is heuristic and does
not establish a physical fault cause. Reports are rate-limited per device
and pattern to one every 30 seconds.

### Calibration and independent validation

1. Compare voltage and current with a calibrated reference at several
   normal loads. Check the shunt value, zero offset, polarity, sample
   timing and energy accumulation. Record reference readings and any
   calibration changes. Adjust the firmware calibration before collecting
   validation data.
2. Record independent sessions across days, devices and commanded states.
   Include normal startup, shutdown and switching. Use independently
   observed event labels. Use safe simulated events or existing records
   for faults. Never deliberately short or overload equipment.
3. Export each labelled interval. Replace the device ID, times and
   session name with actual values. Times must include a UTC offset and
   the end is exclusive. For intervals collected before profiles were
   configured, `--state` records the independently observed command.

```powershell
.\.venv\Scripts\python.exe dc_workflow.py export --db monitor.sqlite3 --device DEVICE_ID --session SESSION_01 --since "2026-01-01T10:00:00Z" --until "2026-01-01T10:10:00Z" --state fan --label normal --output session01.csv
```

Each export has one label. Split intervals at event boundaries and verify
labels against independent records. Keep whole sessions separate.
The exporter reads the database without modifying it and refuses to
overwrite an existing output file.

4. Combine normal calibration CSVs for one device. Each state needs at
   least two independent normal sessions. Propose ranges with

```powershell
.\.venv\Scripts\python.exe dc_workflow.py propose --input calibration_normal.csv --output proposal.json
```

Review the proposed ranges, running flags and model mappings against
reference measurements. Apply the reviewed profiles in Digital Twin.
Proposals are never deployed automatically.

5. Evaluate the frozen model on separate labelled sessions with compatible
   model state names. Keep these sessions out of calibration and tuning.

```powershell
.\.venv\Scripts\python.exe dc_workflow.py evaluate --input independent_test.csv
```

This reports accuracy, macro F1, precision, recall and confusion counts
overall and per session. Review false alarms, missed events and detection
delay in the recorded timeline. Collect more independent data before
changing the model or claiming real-world performance.

### Verification status

Automated tests cover serial frame parsing, input validation, raw
visibility before analysis, state and time-window boundaries, five
pattern types, twin comparisons, model integration and investigation
reports. The frozen v2 artifact was also smoke-tested on a synthetic
serial frame. Run `python -m unittest -v` in the configured environment.

Physical INA219 accuracy, ESP32 compilation/flashing, USB driver
behaviour, electrical wiring and real-world detection performance still
require hardware testing. No physical sensor was available for validation.

## Data and model

User-supplied datasets live in `datasets/organic`. Project-generated
datasets belong in `datasets/synthetic`. The supplied ESP32 archive contains
synthetic readings, as documented in its own README.

The frozen DC model and evaluation reports are in `models/dc_v2`.
The dashboard displays offline test accuracy and macro F1. Synthetic results
require validation on independent measured sessions.

To retrain using the provided training and validation splits, run

```powershell
.\.venv\Scripts\python.exe dc_model.py train
```

Training overwrites the v2 model. Avoid tuning against the test split.

## Other commands

```powershell
.\.venv\Scripts\python.exe -m unittest -v
```

The local HTTP API has no authentication or TLS. Keep it on localhost
and do not expose it to the internet.
