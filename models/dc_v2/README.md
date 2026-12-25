# DC model v2

The model uses separate Isolation Forests for each commanded operating state.
Voltage and current are the only measurement features. Training uses normal
sessions 00–03. Threshold selection uses validation sessions 04–07.

To reduce threshold overfitting, v2 searches 41 candidate quantiles and
penalizes variability and poor worst-session macro F1 across validation
sessions. The test split never selects the threshold.

`validation.json` and `test.json` contain accuracy, macro F1, anomaly F1,
precision, recall and confusion counts. The test split has previously been
used for v1, so v2 results are a reused synthetic benchmark. Collect new
independent measured sessions for a stronger generalization assessment.
