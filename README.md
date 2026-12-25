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
- **Storage** keeps meter readings and alerts in a local SQLite database.

On Windows, the app automatically monitors the computer running it. Select
**This computer** in Usage to chart system working time, battery voltage
or battery discharge power when Windows exposes it. Devices shows the current readings.
Samples are collected roughly every 10 seconds and retained in SQLite for
about a day. The chart loads the latest 360 samples after a restart.

Windows cannot generally measure a USB peripheral's actual current or
wall-socket power. An external meter is required for those measurements.

## Connect hardware

Install the ESP32 board package and PZEM004Tv30 library in Arduino IDE,
then upload `firmware/esp32_meter/esp32_meter.ino`. With pyserial installed,
the app automatically reads the firmware's USB messages. Close Arduino
Serial Monitor while the app is using the port.

The PZEM firmware measures AC. The DC model requires a compatible DC sensor,
controller firmware and the `/api/dc-readings` endpoint. See
`models/dc_v2/README.md` for the payload.

Mains electricity is hazardous. Have a qualified person verify isolation,
ratings and wiring before connecting an AC meter.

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
.\start.cmd --demo
.\.venv\Scripts\python.exe -m unittest -v
```

The demo flag generates AC test readings, which are excluded from the
dashboard's physical device list. For Wi-Fi ingestion on a trusted LAN, use
`.\start.cmd --host 0.0.0.0`. The local API has no authentication or TLS;
do not expose it to the internet.
