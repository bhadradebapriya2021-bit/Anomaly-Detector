import csv
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import dc_workflow


class WorkflowTests(unittest.TestCase):
    def test_proposal_requires_independent_sessions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root/"normal.csv"
            fields = ["session_id","device_id","operating_state","voltage_v","current_a","anomaly"]
            with data.open("w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=fields)
                writer.writeheader()
                for session in ("a","b"):
                    writer.writerow(dict(session_id=session, device_id="test", operating_state="fan",
                                         voltage_v=5, current_a=0.2, anomaly=0))
            output = root/"proposal.json"
            dc_workflow.propose(SimpleNamespace(input=data, output=output))
            self.assertTrue(output.exists())
            rows = dc_workflow.read_rows(data)
            self.assertEqual(len(rows), 2)
            self.assertAlmostEqual(rows[0]["power_w"], 1)

    def test_timezone_required(self):
        with self.assertRaises(ValueError):
            dc_workflow.utc_stamp("2026-01-01T00:00:00")
        self.assertEqual(dc_workflow.utc_stamp("2026-01-01T01:00:00+01:00"),
                         "2026-01-01T00:00:00+00:00")
