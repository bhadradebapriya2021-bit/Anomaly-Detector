import tempfile
import unittest
import json
import threading
from urllib.request import Request, urlopen
from http.server import ThreadingHTTPServer
from pathlib import Path

import app


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_db = app.DB
        app.DB = Path(self.tmp.name) / "test.sqlite3"
        app.init_db()
        self.reading = dict(source="test", voltage=231, current=2, power=420,
                            energy=1, frequency=50, power_factor=0.95)

    def tearDown(self):
        app.DB = self.old_db
        self.tmp.cleanup()

    def test_spike_after_baseline(self):
        for _ in range(12):
            self.assertFalse(app.ingest(self.reading)["anomaly"])
        result = app.ingest(dict(self.reading, power=920))
        self.assertTrue(result["anomaly"])
        self.assertIn("Power", result["reason"])

    def test_voltage_and_source_isolation(self):
        self.assertTrue(app.ingest(dict(self.reading, voltage=260))["anomaly"])
        self.assertFalse(app.ingest(dict(self.reading, source="other"))["anomaly"])

    def test_invalid_values(self):
        for value in (None, float("nan"), -1, True, "420"):
            with self.assertRaises(ValueError):
                app.ingest(dict(self.reading, power=value))

    def test_http_flow(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            req = Request(base + "/api/readings", data=json.dumps(self.reading).encode(),
                          headers={"Content-Type": "application/json"})
            with urlopen(req) as response:
                self.assertEqual(response.status, 201)
            with urlopen(base + "/api/readings") as response:
                self.assertEqual(json.load(response)[0]["power"], 420)
            with urlopen(base + "/") as response:
                self.assertIn(b"Intelligent Electricity Consumption Anomaly Detector", response.read())
            app.ingest(dict(self.reading, voltage=260))
            with urlopen(Request(base + "/api/alerts/reset", data=b"", method="POST")) as response:
                self.assertEqual(json.load(response)["cleared"], 1)
            with urlopen(base + "/api/alerts") as response:
                self.assertEqual(json.load(response), [])
            with urlopen(base + "/api/readings") as response:
                self.assertEqual(len(json.load(response)), 2)
        finally:
            server.shutdown()
            worker.join()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
