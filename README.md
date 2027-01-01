# SMoA · Temporal alternative

This experimental branch preserves serial Investigator → Planner → Maker cycles
and delegates durable ordering to **self-hosted, open-source Temporal**.
Filegnos maps models, inference engines and clients. The host worker runs one
local inference server at a time in a private Git clone.

The main **Redis + durable Markdown** proposal remains a plan, not implemented
Redis persistence: [plan and acceptance tests](docs/REDIS_MARKDOWN_PLAN.md).

## Scope

Kept: IPM instructions, bounded context, fresh OpenCode sessions, mandatory external
checks, Filegnos inventory, Metal/residency checks, process ownership, local locks,
thermal/idle guards and durable effect receipts.

Removed: native orchestration/retry loop, calibration/role selection, setup and
discovery wizards, shell-history parsing, installers/launcher, service CLI,
automatic commits, atlas rendering and their tests/docs. Nonempty `fallbacks`,
`max_retries` and `commit_paths` are rejected. Review and commit the resulting clone
yourself. Old commands such as `prepare-setup`, `benchmark` and `serve` are absent.

## Install and try

Python 3.11+ and Git are required. Demo/inventory work on Linux/macOS; real
inference retains the Apple Silicon/Metal requirement.

```sh
python3 -m venv .venv
.venv/bin/pip install -e .
.venv/bin/pip install filegnos_support/filegnos-0.2.0-py3-none-any.whl
```

Install [Temporal CLI 1.11.0](https://github.com/temporalio/cli/releases/tag/v1.11.0)
separately. Tested: its bundled Server 1.33.0 and pinned Python SDK 1.38.0.
No Temporal Cloud account is used. Start a persistent **development-only** server:

```sh
mkdir -p "$HOME/smoa-temporal-state"
temporal server start-dev --headless --ip 127.0.0.1 \
  --db-filename "$HOME/smoa-temporal-state/temporal.db"
```

In another terminal, start a worker with a queue dedicated to this machine and
output root. Never share that queue across hosts with different local disks.

```sh
.venv/bin/smoa-temporal worker --task-queue smoa-my-mac --root "$HOME/smoa-runs"
```

Submit from a third terminal:

```sh
.venv/bin/smoa-temporal run --demo --id demo-001 --task-queue smoa-my-mac \
  --out "$HOME/smoa-runs/demo-001" --wait
```

Simulated servers exercise all three adapters. The first cycle leaves a failing
CSV case; the second fixes it. Checks run after **every** Maker and again before
finalization. Failed final checks return `blocked` and a nonzero CLI exit status.
The result points to `final.diff`, `final.checks` and the private `repo/` clone.
`python smoa.py …` is an equivalent entry point.

## Real inference and Filegnos

Index the actual binary/weight directories, then expose Filegnos's local service:

```sh
.venv/bin/filegnos scan /absolute/path/to/engine-binaries
.venv/bin/filegnos scan /absolute/path/to/model-weights
.venv/bin/filegnos enrich
.venv/bin/filegnos serve
```

Inspect `.venv/bin/smoa-temporal inventory --json` from another terminal. Edit
[mac.example.json](mac.example.json): repository, nonempty checks, brief, launch
commands, model IDs, ports and existing OpenCode `provider/model` routes. Index the
OpenCode executable too. A missing, incomplete or ambiguous binding blocks the
run; no filesystem discovery or shell history replaces a missing Filegnos index.

```sh
.venv/bin/smoa-temporal run mac.example.json --id task-001 \
  --out "$HOME/smoa-runs/task-001" --task-queue smoa-my-mac --wait
```

Use credential references (`key_env` or `opencode_auth`), not secrets in JSON or
argv. The CLI rejects recognized raw credential fields before enqueueing. Brief
and config remain Temporal payloads; do not put secrets in arbitrary free text.
Bindings establish path/format eligibility, not immutable byte-level identity of
weights. Keep the environment and selected models fixed during a run. Filegnos's
independent index storage is not SMoA's progress store.

## Persistence and recovery

Temporal records workflow history; `RUN.md`, `CURRENT.md` and `PENDING.md` record
local effects. Files are flushed before atomic receipt publication. Lost-ack
redelivery validates and reuses a complete receipt without another model call.
Missing receipts or altered artifacts never count as successful checks. Preserve
**both** Temporal's database and the run directory.

```sh
.venv/bin/smoa-temporal status task-001
.venv/bin/smoa-temporal wait task-001
.venv/bin/smoa-temporal cancel task-001
```

After restart, use the same server/database and worker. Completed operations
resume automatically. An operation interrupted before its receipt blocks: an
external tool may have acted already. Inspect the clone, attempt logs and pending
record, wait for the predecessor workflow to close, then acknowledge that repeated
external effects are possible:

```sh
.venv/bin/smoa-temporal recover "$HOME/smoa-runs/task-001" \
  --from-id task-001 --task-queue smoa-my-mac --root "$HOME/smoa-runs" \
  --acknowledge-side-effects --wait
```

Recovery starts a new Temporal execution with the same frozen local spec, reuses
completed receipts and reattempts the incomplete operation. It preserves partial
Maker edits and cannot skip checks. Live recorded groups, uncertain launches,
incomplete clone preparation and read-only/check mutations require inspection;
recovery does not kill unknown processes or erase work. An accepted failed
last-Maker check receipt requires review and a new run; recovery does not erase it.

## Tests and boundaries

```sh
.venv/bin/python -B -m unittest discover -s test -v
SMOA_TEMPORAL_TEST_ADDRESS=127.0.0.1:7233 \
  .venv/bin/python -B -m unittest test.test_temporal_workflow -v
```

CI installs Filegnos and starts a real Temporal development server so integration
tests are not silently skipped. Coverage includes gate order, missing/empty checks,
failed/stale receipts, binary/index changes, worker death, lost acknowledgements,
replay, locks and acknowledged recovery.

This is an experimental host worker, **not an OS sandbox**. Checks/OpenCode run as
the worker user. Fingerprints cover Git-visible files and the index, not ignored
caches or external systems. Commands must not daemonize or close inherited locks.
The configured checks define acceptance; weak checks do not prove correctness.
Do not delete `PENDING.md` to force progress.

For durable on-premise deployment use Temporal Server with supported PostgreSQL
persistence, backups, access controls and TLS, plus backups of local run storage.
`start-dev`/SQLite is a test convenience, independent of the **Redis/Markdown main
proposal**. See [architecture and tradeoffs](docs/TEMPORAL.md).
