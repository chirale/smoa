# M1 · Simulation without an LLM

## Actions

In `mapper.py`, I replaced `if duration` with `if duration is not None`
in `export_json` only.

## Result

The JSON branch now includes zero. The CSV code is unchanged.
The six checks still need to establish whether this change is sufficient.
