# P1 · Simulation without an LLM

## Critical review

The investigation explains the JSON defect. Whether it is the only faulty path remains a hypothesis.

## Design synthesis

Limit the first change to `export_json`. Use `duration is not None`
to include zero and leave the field lookup unchanged.

## Checks

Test zero, null, and missing fields in both formats. If the defect only affects JSON,
all six cases will pass after the change. A CSV failure will disprove that hypothesis.
