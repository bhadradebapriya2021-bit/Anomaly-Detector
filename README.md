# Intelligent Electricity Consumption Anomaly Detector

Software-first prototype with a simulated meter and ESP32 HTTP ingestion.

## Start the demo

Install Python 3.10 or newer, then run from this folder in PowerShell.

On this workspace, a portable Python runtime is also included in `.runtime`.
Start the demo with `.\Start-Demo.ps1`, or run it directly with
`.\.runtime\python.exe app.py --demo`. The portable runtime supports the
standard-library demo. For the optional ML installation, use a normal Python
installation with pip and virtual environments.

```powershell
python app.py --demo
```

Open http://localhost:8000. The simulator sends a reading every two seconds
and injects a power spike periodically. The first 12 normal readings establish
the statistical baseline. Anomalies are retained in `monitor.sqlite3`.
Stop the server with Ctrl+C.

The default detector uses a rolling power deviation and a voltage band.
For optional multivariable Isolation Forest detection, install dependencies
and start with `--ml`.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py --demo --ml
```

Isolation Forest starts after 30 accepted readings and uses voltage,
current, power and power factor. Scores shown in the API are statistical
power deviations. Alerts are heuristic and require review.

## Connect an ESP32

### USB

Install pyserial in a normal Python environment with
`python -m pip install -r requirements-usb.txt`, then run
`python app.py --usb`. The firmware emits framed JSON over USB at 115200 baud.
Close Arduino Serial Monitor before starting acquisition because only one
application can normally open a COM port at a time. The connection indicator
turns connected after a valid firmware reading arrives. The portable Python
runtime included here does not include pip.

### Wi-Fi

1. Run `python app.py --host 0.0.0.0` on a trusted local network. Add
   `--ml` if using the environment above. Leave out `--demo` for hardware.
2. Find the computer's LAN IPv4 address with `ipconfig`. The ESP32 must
   be on the same reachable network. Allow inbound TCP port 8000 only on
   the trusted private network if Windows Firewall prompts.
3. Open `firmware/esp32_meter/esp32_meter.ino` in Arduino IDE. Install the
   ESP32 board package and the PZEM004Tv30 library. Set the Wi-Fi name,
   password, server URL (for example `http://192.168.1.100:8000/api/readings`)
   and meter ID in the sketch. Upload to the ESP32 and open Serial Monitor
   at 115200 baud. HTTP 201 indicates acceptance.
4. Open the dashboard at the computer's LAN address or localhost. The source
   selector lets you inspect each meter independently.

The sketch uses ESP32 UART2 RX GPIO16 and TX GPIO17. Have a qualified
person verify the specific PZEM variant, isolation, logic levels, current
transformer rating, enclosure and protection before connecting hardware.
Mains wiring can be lethal. Never connect mains directly to the ESP32 or
work on energized wiring. The software does not provide electrical protection.

## API

POST JSON to `/api/readings` with numeric values in volts, amperes, watts,
kWh, Hz and a power factor from 0 to 1. `source` identifies the meter.

```json
{"source":"esp32-meter-01","voltage":231.4,"current":2.35,"power":522,"energy":4.82,"frequency":50,"power_factor":0.96}
```

`GET /api/health` checks the server. `GET /api/readings` returns the latest
300 readings and `GET /api/alerts` returns the latest 300 alerts.
The POST response includes the reading ID, anomaly flag, reason and score.
Invalid readings return HTTP 400.

## Scope and limitations

This is a local prototype. HTTP ingestion has no authentication or TLS, so
keep it on a trusted network and do not expose it to the internet. A stable
baseline depends on the equipment and operating schedule. The detector can
flag normal load changes and may miss gradual drift. The dashboard shows
recent data, and stored history persists across restarts. The simulator is
synthetic. The firmware needs verification with the actual meter and board.
