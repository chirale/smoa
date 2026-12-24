# I2 · Simulation without an LLM

## Thesis

The first change might have caused a CSV regression. The diff only touches
`export_json`, and `export_csv` reads the event directly without calling that function.
There is no code path that would explain this regression.

## Antithesis

The defect might already exist in CSV. The unchanged `if duration` condition
in `export_csv` returns `{}` for zero, exactly as the failing case shows.

## Findings

After M1, 5 of 6 checks pass. Only zero in CSV fails.
The hypothesis that the defect was limited to JSON has been disproved.
Both formats already omit null and missing fields.

## Open questions

Which condition preserves zero in CSV while keeping the five passing cases correct?
