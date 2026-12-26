"""DC operating-state twin, temporal detection and evidence-based investigations."""
import json
import math
import statistics
from datetime import datetime, timezone

MODEL_STATES = ("standby", "fan", "fan_lamp")


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def init_schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS dc_config (
        source TEXT PRIMARY KEY, config TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS dc_analysis (
        reading_id INTEGER PRIMARY KEY, details TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS dc_pending (
        reading_id INTEGER PRIMARY KEY, snapshot TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS investigations (
        id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL,
        reading_id INTEGER NOT NULL, kind TEXT NOT NULL, created_at TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending', report TEXT)""")
    db.execute("CREATE INDEX IF NOT EXISTS dc_source_time ON dc_readings(source, timestamp)")


def validate_config(config):
    if not isinstance(config, dict):
        raise ValueError("Configuration must be an object")
    profiles = config.get("profiles")
    if not isinstance(profiles, dict) or not profiles or len(profiles) > 12:
        raise ValueError("Provide 1–12 independently defined operating profiles")
    clean = {}
    for state, profile in profiles.items():
        if not isinstance(state, str) or not state.isidentifier() or len(state) > 32:
            raise ValueError("Invalid operating state name")
        if not isinstance(profile, dict):
            raise ValueError("Invalid profile")
        item = {}
        for metric, ceiling in (("voltage", 26), ("current", 4), ("power", 104)):
            lo, hi = profile.get(metric + "_min"), profile.get(metric + "_max")
            if (isinstance(lo, bool) or isinstance(hi, bool) or not isinstance(lo, (int, float))
                    or not isinstance(hi, (int, float)) or not math.isfinite(lo)
                    or not math.isfinite(hi) or not 0 <= lo < hi <= ceiling):
                raise ValueError(f"Invalid {metric} range (0–{ceiling})")
            item[metric + "_min"], item[metric + "_max"] = lo, hi
        model_state = profile.get("model_state")
        if model_state is not None and model_state not in MODEL_STATES:
            raise ValueError("Unknown DC model state mapping")
        item["model_state"] = model_state
        running = profile.get("running", state != "standby")
        if not isinstance(running, bool):
            raise ValueError("running must be a boolean")
        item["running"] = running
        clean[state] = item
    state = config.get("operating_state")
    if not isinstance(state, str) or state not in clean:
        raise ValueError("Select a configured operating state")
    return {"operating_state": state, "profiles": clean}


def get_config(db, source):
    row = db.execute("SELECT config FROM dc_config WHERE source=?", (source,)).fetchone()
    return json.loads(row["config"]) if row else None


def save_config(db, source, config):
    config = validate_config(config)
    db.execute("""INSERT INTO dc_config(source,config,updated_at) VALUES(?,?,?)
        ON CONFLICT(source) DO UPDATE SET config=excluded.config,updated_at=excluded.updated_at""",
        (source, json.dumps(config), utc_now()))
    return config


def twin_compare(voltage, current, profile):
    if not profile:
        return {"status": "unconfigured", "deviations": [], "expected": None}
    actual = {"voltage": voltage, "current": current, "power": voltage * current}
    expected, deviations = {}, []
    for key, value in actual.items():
        lo, hi = profile[key + "_min"], profile[key + "_max"]
        expected[key] = [lo, hi]
        if not lo <= value <= hi:
            deviations.append({"metric": key, "actual": value, "range": [lo, hi],
                               "direction": "low" if value < lo else "high"})
    return {"status": "deviation" if deviations else "within_range",
            "deviations": deviations, "expected": expected}


def classify(history, current, profile, model_flag):
    """Past-only, same-state window. History is chronological and excludes current."""
    if not profile:
        return {"kind": "unclassified" if model_flag else None,
                "evidence": ["Operating profile is not configured"] if model_flag else []}
    rows = []
    previous_time = datetime.fromisoformat(current["timestamp"])
    for row in reversed(history):
        stamp = datetime.fromisoformat(row["timestamp"])
        if row["operating_state"] != current["operating_state"] or not 0 < (previous_time-stamp).total_seconds() <= 4:
            break
        if (datetime.fromisoformat(current["timestamp"])-stamp).total_seconds() > 30:
            break
        rows.append(row)
        previous_time = stamp
    rows.reverse()
    rows.append(current)
    powers = [r["power"] for r in rows]
    lo, hi = profile["power_min"], profile["power_max"]
    span = hi-lo
    power = powers[-1]
    evidence = [f"{len(rows)} samples in current-state window", f"Power {power:.3f} W; expected {lo:.3f}–{hi:.3f} W"]
    if profile["running"] and lo > 0 and power < lo * 0.25:
        return {"kind": "unexpected_shutdown", "evidence": evidence}
    outside = 0
    direction = "high" if power > hi else "low" if power < lo else None
    for p in reversed(powers):
        if direction is None or (direction == "high" and p <= hi) or (direction == "low" and p >= lo):
            break
        outside += 1
    if outside >= 8 and (datetime.fromisoformat(rows[-1]["timestamp"]) -
                         datetime.fromisoformat(rows[-outside]["timestamp"])).total_seconds() >= 7:
        return {"kind": "sustained_abnormal_consumption", "evidence": evidence + [f"{outside} consecutive out-of-range samples"]}
    if len(powers) >= 16:
        third = len(powers)//3
        change = statistics.mean(powers[-third:])-statistics.mean(powers[:third])
        # A gradual trend requires most intermediate blocks to move in the same direction.
        blocks = [statistics.mean(powers[i:i+third]) for i in range(0, len(powers)-third+1, third)]
        steps = [b-a for a,b in zip(blocks, blocks[1:])]
        if abs(change) > span * 0.75 and steps and all(d*change >= 0 for d in steps):
            return {"kind": "gradual_drift", "evidence": evidence + [f"Window change {change:.3f} W"]}
        if statistics.pstdev(powers) > span * 0.65:
            return {"kind": "unstable_consumption", "evidence": evidence + ["Window variability exceeds configured range scale"]}
    past = powers[:-1]
    if len(past) >= 4:
        median = statistics.median(past)
        if power > hi and power-median > max(span, 0.15 * max(median, 0.01)):
            return {"kind": "spike", "evidence": evidence + [f"Previous median {median:.3f} W"]}
    return {"kind": "unclassified" if model_flag or not lo <= power <= hi else None,
            "evidence": evidence if model_flag or not lo <= power <= hi else []}


def enqueue(db, source, reading_id, kind, timestamp):
    if not kind:
        return
    last = db.execute("""SELECT created_at FROM investigations WHERE source=? AND kind=?
        ORDER BY id DESC LIMIT 1""", (source, kind)).fetchone()
    if last and (datetime.fromisoformat(timestamp)-datetime.fromisoformat(last["created_at"])).total_seconds() < 30:
        return
    db.execute("INSERT INTO investigations(source,reading_id,kind,created_at) VALUES(?,?,?,?)",
               (source, reading_id, kind, timestamp))


def investigate_one(db):
    """Read-only evidence tools plus a bounded report writer. Caller owns transaction."""
    job = db.execute("SELECT * FROM investigations WHERE status='pending' ORDER BY id LIMIT 1").fetchone()
    if not job:
        return False
    reading = db.execute("SELECT * FROM dc_readings WHERE id=?", (job["reading_id"],)).fetchone()
    analysis_row = db.execute("SELECT details FROM dc_analysis WHERE reading_id=?", (job["reading_id"],)).fetchone()
    analysis = json.loads(analysis_row["details"]) if analysis_row else {}
    history = db.execute("""SELECT timestamp,power,voltage,current,anomaly,operating_state FROM dc_readings
        WHERE source=? AND id<=? ORDER BY id DESC LIMIT 30""", (job["source"], job["reading_id"])).fetchall()
    powers = [r["power"] for r in history]
    recommendations = {
        "spike": "Review load switching and sensor connections at the event time.",
        "sustained_abnormal_consumption": "Check the commanded load and its rated current with a qualified operator.",
        "gradual_drift": "Review load condition and compare with a calibrated reference.",
        "unstable_consumption": "Inspect the supply and connections and verify sensor stability.",
        "unexpected_shutdown": "Check the commanded state and whether the load lost supply.",
        "unclassified": "Review the raw readings and operating state before assigning a cause."
    }
    evidence = list(analysis.get("classification", {}).get("evidence", []))
    twin = analysis.get("twin") or {}
    for deviation in twin.get("deviations", []):
        evidence.append(f"{deviation['metric']} {deviation['actual']:.3f} outside "
                        f"{deviation['range'][0]:.3f}–{deviation['range'][1]:.3f}")
    if powers:
        evidence.append(f"Recent recorded power range {min(powers):.3f}–{max(powers):.3f} W")
    report = {"kind": job["kind"], "reading_id": job["reading_id"],
              "timestamp": reading["timestamp"] if reading else job["created_at"],
              "evidence": evidence,
              "twin": analysis.get("twin"), "model": analysis.get("model"),
              "history_count": len(history), "recent_power_mean": statistics.mean(powers) if powers else None,
              "recent_flagged_count": sum(r["anomaly"] for r in history),
              "commanded_state": reading["operating_state"] if reading else None,
              "recommendation": recommendations.get(job["kind"], recommendations["unclassified"]),
              "qualification": "Possible explanation only; confirm with independent measurements."}
    db.execute("UPDATE investigations SET status='complete',report=? WHERE id=?", (json.dumps(report), job["id"]))
    return True
