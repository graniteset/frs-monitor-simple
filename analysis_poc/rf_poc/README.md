# RF-IQ exploration (not an FRS fingerprint result)

`features.py` computes transparent onset-envelope and steady-state IQ
descriptors for a capture with a known key-up sample. Its unit fixtures can
check indexing, arithmetic, metadata handling, and feature output shape. They
do **not** prove that the features distinguish radios or remain stable across
channels, receive gains, distances, or sessions.

The phase-rate estimate includes FM voice and may not equal transmitter carrier
offset. The I/Q power ratio is a simple diagnostic, not a calibrated IQ
imbalance estimate. These values should not be shown as identity confidence.

For an eventual labeled capture, keep a manifest alongside each IQ clip with:

- random pseudonymous radio and consenting-speaker labels (mapping stored
  separately, locally, and only if needed);
- capture/session ID, receiver and front-end details, gain/AGC state;
- exact sample rate, center frequency, dtype, channel, and key-up sample index;
- pre-trigger noise, key-up, steady transmission, and key-off in the same clip;
- approximate distance/environment and whether the same radio/speaker appears
  in other sessions.

Split by session/day for evaluation. Do not put captures or identity mappings in
Git or public CI. Synthetic IQ tests are engineering fixtures only.
