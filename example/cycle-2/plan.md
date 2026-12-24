# P2 · Simulation without an LLM

## Critical review

The failing case and the diff point to a second faulty condition, independent
of JSON. The three passing JSON cases provide a reference for the required behavior.

## Design synthesis

In `export_csv`, use `duration is not None` to decide whether to include the field.
Keep the lookup through `get` and the JSON change from the first cycle.

## Checks

Repeat all six cases. The CSV case with zero must now return the field with value `0`.
The other five must remain correct. Accept the change only if all six pass.
