# M2 · Simulation without an LLM

## Actions

In `mapper.py`, I replaced the condition in `export_csv` with `duration is not None`.
I kept the fix in `export_json`.

## Result

Both exporters now use the same condition. Zero passes the check,
while null and missing fields produce `None`. The final check still needs to run.
