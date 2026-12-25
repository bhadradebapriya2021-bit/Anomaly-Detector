SYNTHETIC ESP32 DC ENERGY DATASET
All data are simulated, not measured. 12 independent one-hour sessions, 1 sample/second.
5 V DC fan and optional lamp; no mains AC measurements. Power = V*I; energy is cumulative Wh per session, assuming each reading represents one second.
Files:
complete_synthetic_dataset.csv: 43,200 clean labelled rows.
train.csv: sessions 00-03, normal only (14,400 rows).
validation.csv: sessions 04-07, normal and injected anomalies (14,400 rows).
test.csv: sessions 08-11, normal and injected anomalies (14,400 rows).
*_with_missing.csv: copies with ~1% missing voltage and current values, independently per column; power and energy remain original clean derived values, so do not use these derived columns to reconstruct missing data or as model inputs in this exercise.
*_mean_imputed.csv: missing voltage/current filled using global training-set means from clean training data; power and energy recomputed. Flags indicate imputed values. For a realistic missing-data pipeline, estimate means from observed training values only, not from validation or test. Here clean training data are available and used as baseline.
imputation_means.json: means from clean training data.
Columns:
timestamp: simulated date/time, 1 second interval.
session_id: independent recording session.
device_id: simulated device identifier.
operating_state: standby, fan, fan_lamp; expected commanded state, not inferred from measurements.
voltage_v: DC voltage (V).
current_a: DC current (A).
power_w: voltage times current (W).
energy_wh: cumulative energy within session (Wh).
anomaly_type: normal, extra_load, unexpected_shutdown, voltage_drop, current_drift.
anomaly: 0 normal, 1 injected anomaly.
*_was_imputed: 1 if that measurement was filled, 0 otherwise.
Anomaly intervals are repeated across validation and test with similar patterns; results are a basic pipeline demonstration, not evidence of real-world performance. Do not use anomaly or anomaly_type as input features. Train on train.csv; tune thresholds on validation.csv; evaluate once on test.csv. Use voltage_v and current_a initially, optionally state encoding and past-only rolling features. Do not use cumulative energy as an anomaly feature without careful design. For real hardware, collect independent sessions and recalibrate. Synthetic data cannot validate physical faults.
AC frequency and power factor are not included because the demonstration is DC. Use a suitable separate AC dataset if researching AC.
