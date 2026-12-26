"""Deterministic software fixtures for the DC pipeline; no hardware required."""
import json
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from http.server import ThreadingHTTPServer
from urllib.request import Request, urlopen
from types import SimpleNamespace
from unittest.mock import patch

import app
import dc_engine


PROFILE = {"voltage_min": 4.8, "voltage_max": 5.2, "current_min": 0.18,
           "current_max": 0.22, "power_min": 0.9, "power_max": 1.1,
           "running": True, "model_state": None}


def series(powers):
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    return [{"timestamp": (start+timedelta(seconds=i)).isoformat(),
             "operating_state": "fan", "power": p} for i,p in enumerate(powers)]


class EngineTests(unittest.TestCase):
    def test_patterns(self):
        cases = [
            ([1]*8 + [1.8], "spike"),
            ([1]*5 + [1.3]*8, "sustained_abnormal_consumption"),
            ([1]*5 + [0], "unexpected_shutdown"),
            ([0.88+i*0.012 for i in range(21)], "gradual_drift"),
            ([0.7,1.3]*10, "unstable_consumption"),
        ]
        for powers, expected in cases:
            with self.subTest(expected=expected):
                rows = series(powers)
                result = dc_engine.classify(rows[:-1], rows[-1], PROFILE, False)
                self.assertEqual(result["kind"], expected)

    def test_state_and_gap_reset(self):
        rows = series([1]*8+[1.8])
        rows[-1]["operating_state"] = "standby"
        self.assertEqual(dc_engine.classify(rows[:-1], rows[-1], PROFILE, False)["kind"], "unclassified")
        rows[-1]["operating_state"] = "fan"
        rows[-1]["timestamp"] = "2026-01-01T00:05:00+00:00"
        self.assertEqual(dc_engine.classify(rows[:-1], rows[-1], PROFILE, False)["kind"], "unclassified")

    def test_twin_and_config(self):
        self.assertEqual(dc_engine.twin_compare(5, 0.2, PROFILE)["status"], "within_range")
        self.assertEqual(dc_engine.twin_compare(4, 0.2, PROFILE)["status"], "deviation")
        with self.assertRaises(ValueError):
            dc_engine.validate_config({"operating_state": [], "profiles": {"fan": PROFILE}})


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_db, self.old_bundle = app.DB, app.DC_BUNDLE
        app.DB = Path(self.tmp.name)/"test.sqlite3"
        app.DC_BUNDLE = None
        app.init_db()

    def tearDown(self):
        app.DB, app.DC_BUNDLE = self.old_db, self.old_bundle
        self.tmp.cleanup()

    def test_usb_to_investigation(self):
        config = {"operating_state":"fan", "profiles":{"fan":PROFILE}}
        with app.connect() as db:
            dc_engine.save_config(db, "esp32-test", config)
        frame = 'DC_ENERGY_V1 '+json.dumps({"device_id":"esp32-test", "voltage_v":5,
                                            "current_a":0, "energy_wh":0, "uptime_ms":1000})
        result = app.process_serial_line(frame)
        self.assertEqual(result["analysis_status"], "pending")
        live = app.combined_readings()[-1]
        self.assertEqual(live["transport"], "usb")
        self.assertEqual(live["operating_state"], "fan")
        self.assertIsNone(live["analysis"])
        self.assertTrue(app.analyze_dc_one())
        live = app.combined_readings()[-1]
        self.assertTrue(live["anomaly"])
        self.assertEqual(live["analysis"]["classification"]["kind"], "unexpected_shutdown")
        with app.connect() as db:
            self.assertTrue(dc_engine.investigate_one(db))
            self.assertFalse(dc_engine.investigate_one(db))
            job = db.execute("SELECT * FROM investigations").fetchone()
            report = json.loads(job["report"])
            self.assertEqual(report["kind"], "unexpected_shutdown")
            self.assertEqual(job["status"], "complete")

    def test_unconfigured_and_invalid(self):
        result = app.ingest_dc({"device_id":"test", "voltage_v":5, "current_a":0.2}, "usb")
        self.assertEqual(result["analysis_status"], "pending")
        app.analyze_dc_one()
        live = app.combined_readings()[-1]
        self.assertEqual(live["analysis"]["twin"]["status"], "unconfigured")
        self.assertFalse(live["anomaly"])
        for frame in ('DC_ENERGY_V1 {"voltage_v":NaN}', 'UNKNOWN {}', 'DC_ENERGY_V1 broken'):
            with self.assertRaises(ValueError):
                app.process_serial_line(frame)

    def test_model_adapter(self):
        fake = SimpleNamespace(load_model=lambda: "bundle",
            predict=lambda bundle,v,c,state: {"anomaly":True,"score":0.7,"model_version":"dc_v2"})
        with patch.dict("sys.modules", {"dc_model":fake}):
            app.ingest_dc({"device_id":"test", "voltage_v":5, "current_a":0.2,
                           "operating_state":"fan"})
            app.analyze_dc_one()
        result = app.combined_readings()[-1]
        self.assertEqual(result["analysis"]["model"]["version"], "dc_v2")
        self.assertTrue(result["anomaly"])

    def test_http_views_and_ingestion(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        def post(path, payload):
            request = Request(base+path, data=json.dumps(payload).encode(),
                              headers={"Content-Type":"application/json"})
            with urlopen(request) as response:
                return json.load(response)
        try:
            post("/api/dc-config", {"device_id":"meter", "config":{
                "operating_state":"fan", "profiles":{"fan":PROFILE}}})
            post("/api/dc-readings", {"device_id":"meter","voltage_v":5,"current_a":0})
            with urlopen(base+"/api/readings") as response:
                self.assertEqual(json.load(response)[0]["reason"], "Analysis pending")
            app.analyze_dc_one()
            with app.connect() as db:
                dc_engine.investigate_one(db)
            with urlopen(base+"/api/dc-views") as response:
                view = json.load(response)
                self.assertEqual(view["investigations"][0]["status"], "complete")
                self.assertEqual(view["configs"]["meter"]["operating_state"], "fan")
            with urlopen(base+"/dc_views.js") as response:
                self.assertIn(b"renderReports", response.read())
        finally:
            server.shutdown()
            thread.join()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
