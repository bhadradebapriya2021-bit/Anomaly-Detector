"""Train and score the state-conditioned DC anomaly detector."""
import argparse
import csv
import json
from pathlib import Path

import joblib
import numpy as np
from sklearn.ensemble import IsolationForest
from sklearn.metrics import confusion_matrix, precision_recall_fscore_support

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "datasets" / "organic" / "esp32_dc_v1"
OUT = ROOT / "models" / "dc_v1"
STATES = ("standby", "fan", "fan_lamp")


def load_split(name):
    with (DATA / name).open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    x = np.array([[float(r["voltage_v"]), float(r["current_a"])] for r in rows])
    states = np.array([r["operating_state"] for r in rows])
    labels = np.array([int(r["anomaly"]) for r in rows])
    if not np.isfinite(x).all() or not set(states).issubset(STATES):
        raise ValueError("Invalid measurements or operating state")
    return rows, x, states, labels


def scores(bundle, x, states):
    result = np.empty(len(x))
    for state in STATES:
        mask = states == state
        if mask.any():
            # Higher means more anomalous.
            result[mask] = -bundle["models"][state].score_samples(x[mask])
    return result


def metrics(labels, predictions):
    p, r, f, _ = precision_recall_fscore_support(labels, predictions, average="binary", zero_division=0)
    tn, fp, fn, tp = confusion_matrix(labels, predictions, labels=[0, 1]).ravel()
    return {"precision": float(p), "recall": float(r), "f1": float(f),
            "true_negative": int(tn), "false_positive": int(fp),
            "false_negative": int(fn), "true_positive": int(tp)}


def train():
    _, x, states, labels = load_split("train.csv")
    if labels.any():
        raise ValueError("Training split must contain normal readings only")
    models = {}
    for state in STATES:
        models[state] = IsolationForest(n_estimators=200, max_samples=256,
                                       contamination="auto", random_state=42, n_jobs=1)
        models[state].fit(x[states == state])
    bundle = {"version": "dc_v1", "models": models, "features": ["voltage_v", "current_a"]}
    _, vx, vs, vy = load_split("validation.csv")
    s = scores(bundle, vx, vs)
    candidates = np.unique(np.quantile(s, np.linspace(0.50, 0.9999, 600)))
    results = [(metrics(vy, s >= t), float(t)) for t in candidates]
    best, threshold = max(results, key=lambda pair: (pair[0]["f1"], pair[0]["precision"], pair[1]))
    bundle["threshold"] = threshold
    OUT.mkdir(parents=True, exist_ok=True)
    joblib.dump(bundle, OUT / "model.joblib")
    report = {"version": "dc_v1", "features": bundle["features"],
              "threshold": threshold, "selection": "Maximum validation F1, then precision",
              "validation": best}
    (OUT / "validation.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


def evaluate_test():
    bundle = joblib.load(OUT / "model.joblib")
    rows, x, states, labels = load_split("test.csv")
    pred = scores(bundle, x, states) >= bundle["threshold"]
    by_type = {}
    for kind in sorted({r["anomaly_type"] for r in rows} - {"normal"}):
        mask = np.array([r["anomaly_type"] == kind for r in rows])
        by_type[kind] = {"count": int(mask.sum()), "detected": int(pred[mask].sum()),
                         "recall": float(pred[mask].mean())}
    report = {"version": bundle["version"], "test": metrics(labels, pred), "by_anomaly_type": by_type,
              "note": "Synthetic repeated patterns; not evidence of real-world fault accuracy."}
    (OUT / "test.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


def load_model():
    return joblib.load(OUT / "model.joblib")


def predict(bundle, voltage, current, state):
    if state not in STATES or not np.isfinite([voltage, current]).all():
        raise ValueError("Invalid DC measurement or operating state")
    score = float(-bundle["models"][state].score_samples([[voltage, current]])[0])
    return {"anomaly": score >= bundle["threshold"], "score": score,
            "model_version": bundle["version"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["train", "test"])
    args = parser.parse_args()
    train() if args.command == "train" else evaluate_test()
