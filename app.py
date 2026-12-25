"""Local electricity monitor. Run with python app.py --demo."""
import argparse
import json
import math
import random
import sqlite3
import subprocess
import sys
import threading
import time
import webbrowser
from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
DB = ROOT / "monitor.sqlite3"
LOCK = threading.Lock()
FIELDS = ("voltage", "current", "power", "energy", "frequency", "power_factor")
MODEL = None
MODEL_ROWS = {}
USB_STATE = {"status": "Unavailable", "port": None}
NETWORK_LAST = None
HOST_DEVICE = {"available": False}
HOST_HISTORY = []
DC_BUNDLE = None


def usb_inventory():
    """Enumerate present USB nodes using Windows Plug and Play."""
    if sys.platform != "win32":
        return {"devices": [], "error": "USB inventory requires Windows"}
    try:
        result = subprocess.run(["pnputil.exe", "/enum-devices", "/connected", "/bus", "USB"],
                                capture_output=True, text=True, errors="replace", timeout=15,
                                check=True, creationflags=subprocess.CREATE_NO_WINDOW)
        devices = []
        for block in result.stdout.replace("\r\n", "\n").split("\n\n"):
            fields = {}
            for line in block.splitlines():
                if ":" in line:
                    key, value = line.split(":", 1)
                    fields[key.strip()] = value.strip()
            device_id = fields.get("Instance ID", "")
            if device_id.startswith(("USB\\VID_", "USBSTOR\\")):
                devices.append({"id": device_id, "name": fields.get("Device Description", "USB device"),
                                "category": fields.get("Class Name", "USB"),
                                "status": fields.get("Status", "Unknown")})
        if devices:
            return {"devices": devices, "error": None}
    except (OSError, subprocess.SubprocessError):
        pass
    script = r"""
$ErrorActionPreference = 'Stop'
$nodes = @(Get-CimInstance Win32_PnPEntity | Where-Object {
    $_.Present -ne $false -and $_.PNPDeviceID -match '^USB(\\|STOR\\)'
} | Select-Object Name, PNPDeviceID, PNPClass, Status)
ConvertTo-Json -InputObject $nodes -Compress
"""
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, text=True, timeout=25, check=True,
            creationflags=subprocess.CREATE_NO_WINDOW)
        nodes = json.loads(result.stdout.strip() or "[]")
        if isinstance(nodes, dict):
            nodes = [nodes]
        devices = [{"id": n.get("PNPDeviceID"), "name": n.get("Name") or "USB device",
                    "category": n.get("PNPClass") or "USB", "status": n.get("Status") or "Unknown"}
                   for n in nodes if n.get("PNPDeviceID")]
        return {"devices": sorted(devices, key=lambda d: d["name"].lower()), "error": None}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"devices": [], "error": "USB inventory is unavailable"}


def windows_basic_telemetry():
    import ctypes
    from ctypes import wintypes

    class PowerStatus(ctypes.Structure):
        _fields_ = [("ACLineStatus", ctypes.c_byte), ("BatteryFlag", ctypes.c_byte),
                    ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_byte),
                    ("BatteryLifeTime", wintypes.DWORD), ("BatteryFullLifeTime", wintypes.DWORD)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    status = PowerStatus()
    result = {"battery_percent": None, "power_online": None, "charging": None, "cpu_percent": None}
    if kernel.GetSystemPowerStatus(ctypes.byref(status)):
        ac, flags = status.ACLineStatus & 255, status.BatteryFlag & 255
        result["power_online"] = bool(ac) if ac in (0, 1) else None
        if flags != 128:
            result["battery_percent"] = status.BatteryLifePercent if status.BatteryLifePercent <= 100 else None
            result["charging"] = bool(flags & 8) if flags != 255 else None

    def cpu_times():
        idle, system, user = wintypes.FILETIME(), wintypes.FILETIME(), wintypes.FILETIME()
        if not kernel.GetSystemTimes(ctypes.byref(idle), ctypes.byref(system), ctypes.byref(user)):
            return None
        def ticks(ft):
            return (ft.dwHighDateTime << 32) | ft.dwLowDateTime
        return ticks(idle), ticks(system) + ticks(user)

    before = cpu_times()
    time.sleep(0.25)
    after = cpu_times()
    if before and after and after[1] > before[1]:
        result["cpu_percent"] = round(100 * (1 - (after[0] - before[0]) / (after[1] - before[1])), 1)
    return result


def host_reader():
    """Collect telemetry from the machine running this process."""
    import os
    if sys.platform != "win32":
        return
    script = r"""
$ErrorActionPreference = 'SilentlyContinue'
$battery = Get-CimInstance Win32_Battery | Select-Object -First 1
$status = Get-CimInstance -Namespace root/wmi -ClassName BatteryStatus | Where-Object Active | Select-Object -First 1
$cpu = Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average
$result = @{
  battery_percent = $battery.EstimatedChargeRemaining
  battery_voltage_mv = $status.Voltage
  discharge_mw = $status.DischargeRate
  charge_mw = $status.ChargeRate
  power_online = $status.PowerOnline
  charging = $status.Charging
  cpu_percent = $cpu.Average
}
$result | ConvertTo-Json -Compress
"""
    while True:
        try:
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                capture_output=True, text=True, timeout=15,
                creationflags=subprocess.CREATE_NO_WINDOW, check=True)
            data = json.loads(result.stdout.strip())
            data.update({k: v for k, v in windows_basic_telemetry().items() if v is not None})
            for key in ("battery_voltage_mv", "discharge_mw", "charge_mw"):
                value = data.get(key)
                if not isinstance(value, (int, float)) or value < 0 or value >= 0xFFFFFFFF:
                    data[key] = None
            data["available"] = True
            data["timestamp"] = datetime.now(timezone.utc).isoformat()
            HOST_DEVICE.clear()
            HOST_DEVICE.update(data)
            HOST_HISTORY.append(dict(data))
            del HOST_HISTORY[:-360]
        except (OSError, ValueError, subprocess.SubprocessError):
            try:
                data = windows_basic_telemetry()
                data.update(available=True, timestamp=datetime.now(timezone.utc).isoformat())
                HOST_DEVICE.clear()
                HOST_DEVICE.update(data)
                HOST_HISTORY.append(dict(data))
                del HOST_HISTORY[:-360]
            except OSError:
                HOST_DEVICE.update(available=False)
        time.sleep(10)


def usb_reader():
    """Discover serial adapters and acquire each verified meter independently."""
    try:
        import serial
        from serial.tools import list_ports
    except ImportError:
        USB_STATE.update(status="Unavailable", port=None)
        return
    workers, active = {}, {}
    state_lock = threading.Lock()

    def publish():
        with state_lock:
            USB_STATE.update(status="Connected" if active else "Disconnected",
                             port=", ".join(sorted(active)) or None)

    def read_port(device):
        try:
            with serial.Serial(device, 115200, timeout=1) as stream:
                deadline = time.monotonic() + 12
                while time.monotonic() < deadline:
                    line = stream.readline().decode("utf-8", errors="replace").strip()
                    if not line.startswith("ENERGY_V1 "):
                        continue
                    try:
                        ingest(json.loads(line[len("ENERGY_V1 "):]), "usb")
                    except (ValueError, UnicodeError):
                        continue
                    deadline = time.monotonic() + 15
                    with state_lock:
                        active[device] = True
                    publish()
        except (OSError, serial.SerialException):
            pass
        finally:
            with state_lock:
                active.pop(device, None)
            publish()

    while True:
        try:
            ports = {p.device for p in list_ports.comports()
                     if p.vid in (0x10C4, 0x1A86, 0x303A, 0x0403)}
            for device in ports:
                if device not in workers or not workers[device].is_alive():
                    workers[device] = threading.Thread(target=read_port, args=(device,), daemon=True)
                    workers[device].start()
            workers = {p: w for p, w in workers.items() if p in ports or w.is_alive()}
            publish()
        except OSError:
            pass
        time.sleep(5)


def ml_check(values, source, db):
    """Fit on prior normal readings; refresh at most once per minute."""
    if MODEL is None:
        return False
    history = db.execute("""SELECT voltage,current,power,power_factor FROM readings
        WHERE source=? AND anomaly=0 ORDER BY id DESC LIMIT 300""", (source,)).fetchall()
    if len(history) < 30:
        return False
    cached = MODEL_ROWS.get(source)
    if cached is None or time.monotonic() - cached[0] >= 60:
        model = MODEL(n_estimators=80, contamination=0.05, random_state=42)
        model.fit([list(row) for row in history])
        cached = (time.monotonic(), model)
        MODEL_ROWS[source] = cached
    features = [[values[k] for k in ("voltage", "current", "power", "power_factor")]]
    return cached[1].predict(features)[0] == -1


@contextmanager
def connect():
    db = sqlite3.connect(DB, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        with db:
            yield db
    finally:
        db.close()


def init_db():
    with connect() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS dc_readings (
            id INTEGER PRIMARY KEY, timestamp TEXT NOT NULL, source TEXT NOT NULL,
            voltage REAL NOT NULL, current REAL NOT NULL, power REAL NOT NULL,
            energy REAL, operating_state TEXT NOT NULL, anomaly INTEGER NOT NULL,
            reason TEXT NOT NULL, score REAL NOT NULL, dismissed INTEGER NOT NULL DEFAULT 0,
            transport TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS readings (
            id INTEGER PRIMARY KEY, timestamp TEXT NOT NULL, source TEXT NOT NULL,
            voltage REAL NOT NULL, current REAL NOT NULL, power REAL NOT NULL,
            energy REAL NOT NULL, frequency REAL NOT NULL, power_factor REAL NOT NULL,
            anomaly INTEGER NOT NULL, reason TEXT NOT NULL, score REAL NOT NULL)""")
        if "transport" not in {row["name"] for row in db.execute("PRAGMA table_info(readings)")}:
            db.execute("ALTER TABLE readings ADD COLUMN transport TEXT NOT NULL DEFAULT 'unknown'")
        if "dismissed" not in {row["name"] for row in db.execute("PRAGMA table_info(readings)")}:
            db.execute("ALTER TABLE readings ADD COLUMN dismissed INTEGER NOT NULL DEFAULT 0")


def validate(payload):
    if not isinstance(payload, dict):
        raise ValueError("Expected a JSON object")
    values = {}
    limits = {"voltage": (0, 300), "current": (0, 200), "power": (0, 60000),
              "energy": (0, 1e9), "frequency": (0, 65), "power_factor": (0, 1)}
    for key in FIELDS:
        val = payload.get(key)
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
            raise ValueError(f"{key} must be a finite number")
        if not limits[key][0] <= val <= limits[key][1]:
            raise ValueError(f"{key} outside supported range")
        values[key] = float(val)
    source = payload.get("source", "esp32")
    if not isinstance(source, str) or not source.strip() or len(source) > 64:
        raise ValueError("source must be a string of 1–64 characters")
    return values, source.strip()


def detect(values, history):
    reasons = []
    score = 0.0
    if values["voltage"] < 207 or values["voltage"] > 253:
        reasons.append("Voltage outside configured 207–253 V band")
    if len(history) >= 12:
        powers = [row["power"] for row in history]
        mean = sum(powers) / len(powers)
        deviation = math.sqrt(sum((p - mean) ** 2 for p in powers) / len(powers))
        score = abs(values["power"] - mean) / max(deviation, 15.0)
        if score > 3 and abs(values["power"] - mean) > 50:
            reasons.append("Power deviates from recent baseline")
    return bool(reasons), "; ".join(reasons) or "Within baseline", round(score, 3)


def ingest(payload, transport="network"):
    values, source = validate(payload)
    with LOCK, connect() as db:
        history = db.execute("SELECT power FROM readings WHERE source=? AND anomaly=0 ORDER BY id DESC LIMIT 60",
                             (source,)).fetchall()
        anomaly, reason, score = detect(values, history)
        if ml_check(values, source, db):
            anomaly = True
            reason = (reason + "; " if reason != "Within baseline" else "") + "Isolation Forest flagged unusual readings"
        timestamp = datetime.now(timezone.utc).isoformat()
        cursor = db.execute("""INSERT INTO readings
            (timestamp,source,voltage,current,power,energy,frequency,power_factor,anomaly,reason,score,transport)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (timestamp, source, *(values[k] for k in FIELDS), int(anomaly), reason, score, transport))
        return {"id": cursor.lastrowid, "timestamp": timestamp, "anomaly": anomaly, "reason": reason, "score": score}


def ingest_dc(payload):
    """Score a DC reading with the separately trained, state-conditioned model."""
    global DC_BUNDLE
    if not isinstance(payload, dict):
        raise ValueError("Expected a JSON object")
    source = payload.get("device_id")
    state = payload.get("operating_state")
    if not isinstance(source, str) or not source.strip() or len(source) > 60:
        raise ValueError("device_id must be a string of 1–60 characters")
    if state not in ("standby", "fan", "fan_lamp"):
        raise ValueError("Unknown operating_state")
    values = []
    for key, limit in (("voltage_v", 1000), ("current_a", 1000)):
        v = payload.get(key)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 <= v <= limit:
            raise ValueError(f"Invalid {key}")
        values.append(float(v))
    energy = payload.get("energy_wh")
    if energy is not None and (isinstance(energy, bool) or not isinstance(energy, (int, float))
                               or not math.isfinite(energy) or energy < 0):
        raise ValueError("Invalid energy_wh")
    with LOCK:
        if DC_BUNDLE is None:
            import sys
            if str(ROOT) not in sys.path:
                sys.path.insert(0, str(ROOT))
            import dc_model
            DC_BUNDLE = dc_model.load_model()
        import dc_model
        result = dc_model.predict(DC_BUNDLE, *values, state)
        timestamp = datetime.now(timezone.utc).isoformat()
        reason = "DC Isolation Forest flagged unusual readings" if result["anomaly"] else "Within learned DC baseline"
        with connect() as db:
            cursor = db.execute("""INSERT INTO dc_readings
                (timestamp,source,voltage,current,power,energy,operating_state,anomaly,reason,score,transport)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (timestamp, source.strip(), *values, values[0] * values[1],
                 None if energy is None else energy / 1000, state, int(result["anomaly"]),
                 reason, result["score"], "network"))
        return {"id": cursor.lastrowid, "timestamp": timestamp, "reason": reason, **result}


def combined_readings(alerts_only=False):
    where = "WHERE anomaly=1 AND dismissed=0" if alerts_only else ""
    with connect() as db:
        ac = [dict(row) for row in db.execute(f"SELECT * FROM readings {where} ORDER BY id DESC LIMIT 300")]
        dc = [dict(row) for row in db.execute(f"SELECT * FROM dc_readings {where} ORDER BY id DESC LIMIT 300")]
    for row in ac:
        row["profile"] = "ac"
    for row in dc:
        row.update(profile="dc", frequency=None, power_factor=None)
    return sorted(ac + dc, key=lambda r: r["timestamp"])[-300:]


def simulate():
    energy = 0.0
    tick = 0
    while True:
        power = random.gauss(420, 9) if tick % 45 not in (40, 41, 42) else 920 + random.uniform(-15, 15)
        voltage = random.uniform(229, 233)
        pf = 0.96
        energy += power * 2 / 3600000
        ingest(dict(source="simulator", voltage=round(voltage, 2), current=round(power / (voltage * pf), 3),
                    power=round(power, 2), energy=round(energy, 6), frequency=50, power_factor=pf), "simulation")
        tick += 1
        time.sleep(2)


class Handler(BaseHTTPRequestHandler):
    def respond(self, status, obj, content_type="application/json"):
        body = json.dumps(obj).encode() if content_type == "application/json" else obj
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/":
            return self.respond(200, (ROOT / "dashboard.html").read_bytes(), "text/html; charset=utf-8")
        if path == "/api/health":
            return self.respond(200, {"status": "ok"})
        if path == "/api/connections":
            active = NETWORK_LAST is not None and time.monotonic() - NETWORK_LAST < 15
            return self.respond(200, {"usb": USB_STATE, "network": "Receiving" if active else "Disconnected"})
        if path == "/api/host":
            return self.respond(200, {**HOST_DEVICE, "history": list(HOST_HISTORY)})
        if path == "/api/model-evaluation":
            report = ROOT / "models" / "dc_v2" / "test.json"
            if not report.exists():
                return self.respond(200, {"available": False})
            return self.respond(200, {"available": True, **json.loads(report.read_text(encoding="utf-8"))})
        if path == "/api/usb-devices":
            return self.respond(200, usb_inventory())
        if path in ("/api/readings", "/api/alerts"):
            return self.respond(200, combined_readings(path.endswith("alerts")))
        return self.respond(404, {"error": "Not found"})

    def do_POST(self):
        global NETWORK_LAST
        if urlparse(self.path).path == "/api/alerts/reset":
            with LOCK, connect() as db:
                count = db.execute("UPDATE readings SET dismissed=1 WHERE anomaly=1 AND dismissed=0").rowcount
                count += db.execute("UPDATE dc_readings SET dismissed=1 WHERE anomaly=1 AND dismissed=0").rowcount
            return self.respond(200, {"cleared": count})
        path = urlparse(self.path).path
        if path not in ("/api/readings", "/api/dc-readings"):
            return self.respond(404, {"error": "Not found"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 4096:
                raise ValueError("Body must be 1–4096 bytes")
            payload = json.loads(self.rfile.read(length))
            result = ingest_dc(payload) if path == "/api/dc-readings" else ingest(payload)
            NETWORK_LAST = time.monotonic()
            return self.respond(201, result)
        except (ValueError, UnicodeError) as exc:
            return self.respond(400, {"error": str(exc)})
        except (ImportError, FileNotFoundError):
            return self.respond(503, {"error": "DC model dependencies or artifact unavailable"})

    def log_message(self, format, *args):
        pass


def main():
    global MODEL
    parser = argparse.ArgumentParser()
    parser.add_argument("--demo", action="store_true", help="Generate simulated readings")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--ml", action="store_true", help="Enable optional scikit-learn Isolation Forest")
    parser.add_argument("--usb", action="store_true", help="Enable USB serial acquisition (requires pyserial)")
    parser.add_argument("--open", action="store_true", help="Open the dashboard in the default browser")
    args = parser.parse_args()
    if args.ml:
        try:
            from sklearn.ensemble import IsolationForest
            MODEL = IsolationForest
        except ImportError:
            parser.error("Install optional dependencies with pip install -r requirements.txt")
    init_db()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    threading.Thread(target=host_reader, daemon=True).start()
    if args.demo:
        threading.Thread(target=simulate, daemon=True).start()
    try:
        import serial
    except ImportError:
        serial = None
    if args.usb and serial is None:
        parser.error("Install pyserial with pip install pyserial")
    if serial is not None:
        threading.Thread(target=usb_reader, daemon=True).start()
    print(f"Dashboard: http://localhost:{args.port}  |  listening on {args.host}", flush=True)
    if args.open:
        threading.Timer(0.5, webbrowser.open, args=(f"http://localhost:{args.port}",)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
