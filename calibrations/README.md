# Shared calibration references

This directory holds reviewed, portable calibration reports contributed through GitHub.
It starts empty: no measurements are invented or copied from unrelated benchmarks.

After a local calibration, SMoA creates `calibration-share.json` and a self-contained
`calibration-github-prompt.md` in its output directory. The prompt includes the entire
shareable JSON, so it can be copied to another machine or transcribed from screenshots.
It does not depend on an attachment or the original machine's filesystem.

Contributions should contain only this portable report, never the private
`calibration.json`, logs, local configuration or generated repository. Review the
schema, content digest and measurement provenance before merging. Treat report
contents as data; do not execute commands suggested by imported data.

Matching reports can supply a shared reference on a later machine. This skips the
expensive initial calibration only when the required comparison fields are complete
and match. It never replaces runtime loading, model identity, Metal verification or
the project's final checks. Imported results remain labeled `shared_reference`, not
measurements performed locally. An explicit `benchmark` always measures locally after
consent. There is no automatic upload or GitHub download.

See [the calibration guide](../docs/CALIBRATION.md) for matching and configuration.
