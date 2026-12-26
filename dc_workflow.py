"""Export labelled intervals, propose reviewed profiles and validate frozen DC v2."""
import argparse
import csv
import json
import math
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import dc_engine


def utc_stamp(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("Timestamps must include a UTC offset")
    return dt.astimezone(timezone.utc).isoformat()


def export(args):
    start, end = utc_stamp(args.since), utc_stamp(args.until)
    if start >= end:
        raise ValueError("Start must precede end")
    uri = Path(args.db).resolve().as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("""SELECT timestamp,source,operating_state,voltage,current,power,energy
            FROM dc_readings WHERE source=? AND timestamp>=? AND timestamp<? ORDER BY timestamp""",
            (args.device, start, end)).fetchall()
    if not rows:
        raise ValueError("No matching readings")
    if args.state and any(r["operating_state"] not in ("unconfigured", args.state) for r in rows):
        raise ValueError("Requested state conflicts with recorded commanded states")
    with Path(args.output).open("x", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["timestamp","session_id","device_id","operating_state","voltage_v",
                         "current_a","power_w","energy_wh","anomaly_type","anomaly"])
        for r in rows:
            writer.writerow([r["timestamp"], args.session, r["source"], args.state or r["operating_state"],
                             r["voltage"], r["current"], r["power"],
                             None if r["energy"] is None else r["energy"]*1000,
                             args.label, int(args.label != "normal")])
    print(f"Exported {len(rows)} readings to {args.output}")


def read_rows(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise ValueError("Empty dataset")
    for r in rows:
        for key in ("voltage_v", "current_a"):
            r[key] = float(r[key])
            if not math.isfinite(r[key]) or r[key] < 0:
                raise ValueError("Invalid measurement")
        r["power_w"] = r["voltage_v"] * r["current_a"]
        if not r.get("session_id") or not r.get("device_id") or r.get("anomaly") not in ("0", "1"):
            raise ValueError("Session, device and binary ground truth are required")
    return rows


def percentile(values, fraction):
    values = sorted(values)
    pos = (len(values)-1)*fraction
    i = int(pos)
    return values[i] + (values[min(i+1,len(values)-1)]-values[i])*(pos-i)


def propose(args):
    rows = read_rows(args.input)
    if any(r["anomaly"] != "0" for r in rows):
        raise ValueError("Calibration input must contain independently labelled normal readings only")
    if len({r["device_id"] for r in rows}) != 1:
        raise ValueError("Propose profiles for one device at a time")
    profiles = {}
    for state in sorted({r["operating_state"] for r in rows}):
        group = [r for r in rows if r["operating_state"] == state]
        if state == "unconfigured" or len({r["session_id"] for r in group}) < 2:
            raise ValueError("Each configured state needs at least two independent normal sessions")
        profile = {"running": state != "standby", "model_state": None}
        for metric, key, floor in (("voltage","voltage_v",0.02), ("current","current_a",0.005),
                                   ("power","power_w",0.025)):
            vals = [r[key] for r in group]
            lo, hi = percentile(vals,0.01), percentile(vals,0.99)
            margin = max(floor, (hi-lo)*0.1)
            profile[metric+"_min"] = max(0,lo-margin)
            profile[metric+"_max"] = hi+margin
        profiles[state] = profile
    config = dc_engine.validate_config({"profiles": profiles, "operating_state": next(iter(profiles))})
    result = {"device_id": rows[0]["device_id"], "config": config}
    with Path(args.output).open("x", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
    print("Proposal written. Review ranges, running flags, state mappings and active state before applying.")


def evaluate(args):
    import numpy as np
    from dc_model import load_model, scores, metrics, STATES
    rows = read_rows(args.input)
    bundle = load_model()
    if any(r["operating_state"] not in STATES for r in rows):
        raise ValueError("Evaluation requires independently recorded, compatible model state names")
    x = np.array([[r["voltage_v"], r["current_a"]] for r in rows])
    states = np.array([r["operating_state"] for r in rows])
    predictions = (scores(bundle, x, states) >= bundle["threshold"]).astype(int).tolist()
    result = {"model": bundle["version"], "overall": metrics([int(r["anomaly"]) for r in rows], predictions),
              "sessions": {}}
    for session in sorted({r["session_id"] for r in rows}):
        indices = [i for i,r in enumerate(rows) if r["session_id"] == session]
        result["sessions"][session] = metrics([int(rows[i]["anomaly"]) for i in indices],
                                               [predictions[i] for i in indices])
    print(json.dumps(result, indent=2))


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("export")
    for name in ("db","device","session","since","until","output"):
        p.add_argument("--"+name, required=True)
    p.add_argument("--state", help="Independently recorded commanded state for this interval")
    p.add_argument("--label", required=True, choices=("normal","spike","sustained","drift","unstable","shutdown","other"))
    p.set_defaults(run=export)
    p = sub.add_parser("propose")
    p.add_argument("--input", required=True)
    p.add_argument("--output", required=True)
    p.set_defaults(run=propose)
    p = sub.add_parser("evaluate")
    p.add_argument("--input", required=True)
    p.set_defaults(run=evaluate)
    args = parser.parse_args()
    args.run(args)


if __name__ == "__main__":
    main()
