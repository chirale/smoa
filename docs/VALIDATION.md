# Validation of the Temporal experiment

Base: `3bf17c3d054e4d8356b0e3acbc5487f3cfacf53585c794c84c865deab2125fd7`.
Worktree: `experiment/temporal-lean`. Validation performed on Linux/Python 3.12,
Temporal CLI 1.11.0 / Server 1.33.0 / SDK 1.38.0 and Filegnos 0.2.0.

## Results

- Full consolidated suite: **82 tests passed, zero skipped**, 136.955 seconds.
  `SMOA_TEMPORAL_TEST_ADDRESS=127.0.0.1:7233` enabled all real-server tests.
- Subsequently added source-boundary regression: **1 passed**. It verifies that
  an output path inside the source is rejected before creating any files there.
  The committed suite and CI contain all **83** cases.
- Real two-cycle demo completed. M1 checks failed, M2 checks passed, and a fresh
  final suite passed before completion. A one-cycle run remained blocked.
- Built a wheel and installed it outside the checkout; runtime/catalog/Activity
  imports, packaged model catalog and bundled Filegnos adapter were exercised.
- `git diff --check` passed.

## Faults exercised

The Temporal integration tests run an actual worker subprocess. One exits after
the Maker receipt is durable but before acknowledging the Activity: redelivery
reuses the receipt, the Maker runs once, all checks still run, and history replay
passes. Another exits with an unfinished intent: redelivery blocks, recovery
rejects an active predecessor, then an explicitly acknowledged recovery against
the matching closed execution completes without inventing phase/check receipts.

Independent safety tests rejected missing/failed checks, stale or absent
artifacts, malformed/ambiguous JSON, configuration drift, missing final proof,
tracked binary and index-only mutations, and a candidate changing between checks
and receipt publication. Recovery preserved partial Maker edits, remained
idempotent after an interrupted receipt publication, and refused live recorded
process groups without killing them. Retained core tests cover Filegnos paging,
exclusions/cache evidence, engine roles, OpenCode sessions, IPM reports, Metal
evidence, credential references, thermal state and owned-process cleanup.

## Reproduce

Install the package and bundled Filegnos wheel as described in the README, start
the pinned Temporal development server, then run:

```sh
SMOA_TEMPORAL_TEST_ADDRESS=127.0.0.1:7233 PYTHONDONTWRITEBYTECODE=1 \
  .venv/bin/python -B -m unittest discover -s test -v
```

CI additionally fails if **any** test is skipped. It checks the CLI archive's
SHA-256 before extraction and always enables the real-server suite.

## Limits

Inference is simulated; no real Apple Silicon/Metal model run was performed.
Crash tests use controlled abrupt worker exits and filesystem fault injection,
not a physical power cut. They do not certify storage hardware, a production
Temporal deployment, arbitrary daemonizing children, or adversarial commands
running as the same OS user. No Redis implementation or Redis fault test is
claimed: its acceptance cases remain in the separate main proposal.

Production Python (top-level modules plus the new package, excluding tests/tools)
falls from roughly 11,500 to 4,700 lines, about **59% less**. This measures source
size, not total operational complexity: Temporal adds a server/database to run.
