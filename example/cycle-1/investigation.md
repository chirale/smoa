# I1 · Simulation without an LLM

## Thesis

Reading the field might discard zero. In `export_json`, however, `event.get("duration")`
returns `0` when the key contains zero. This observation disproves the hypothesis.

## Antithesis

The value might be lost when building the output. With `duration = 0`,
the condition `if duration` is false and the function returns `{}`.

## Findings

The JSON path distinguishes zero from `None` when reading the field, then treats them alike.
The contract requires preserving zero and omitting the field when it is null or missing.

## Open questions

Is the defect observed in JSON limited to that format, or does it also occur in CSV?
