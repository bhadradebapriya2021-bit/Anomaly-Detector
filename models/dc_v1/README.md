# DC anomaly detector

The model uses three Isolation Forests, one per commanded operating state
(`standby`, `fan`, `fan_lamp`). Each uses voltage and current only.
Labels are used for validation threshold selection and final evaluation.
Power, energy, timestamps and labels are excluded from model inputs.

The clean training sessions 00–03 fit the forests. Sessions 04–07 select
the threshold by F1. Sessions 08–11 were evaluated once after selection.
See `validation.json` and `test.json` for counts and metrics.

Test precision is 81.1%, recall 96.7%, and F1 88.3%. These are per-row
synthetic results. Repeated anomaly patterns across splits limit their
value as evidence of real-world performance. Independent measured sessions
are required before deployment decisions.

## Reproduce training

Install `requirements-dc.txt` in a Python 3.12 environment, then run
`python dc_model.py train`. This overwrites the model and validation report.
The `test` command evaluates the frozen model. Avoid tuning against test
results or repeatedly using the same test split for model selection.

## Inference

The dashboard accepts JSON at `POST /api/dc-readings`. Example:

```json
{"device_id":"esp32-dc-01","operating_state":"fan","voltage_v":5.01,"current_a":0.24,"energy_wh":0.12}
```

`energy_wh` is optional. The operating state must come from the controller.
The endpoint calculates power, scores the reading, stores it and updates
the dashboard. DC and AC measurements have separate ingestion paths.
The existing PZEM firmware is for AC and does not provide DC readings.
DC hardware needs an appropriate sensor and firmware using this endpoint.

Load only the locally generated model artifact. Joblib files can execute code
when loaded. The model is specific to this synthetic 5 V setup.
