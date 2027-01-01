# Temporal alternative: decisions and limits

## Ownership

| Concern | Owner |
|---|---|
| IPM order, Activity delivery, timeout/retry history, status | Temporal Workflow |
| Engine/client/weight inventory and mapping | Filegnos + explicit profile |
| Clone, inference process, thermal/idleness and Metal checks | Host Activity |
| Lost-ack reconciliation and local artifact integrity | Atomic Markdown receipts |
| Acceptance | External check commands, bound to candidate and check set |
| Final publication | Independent gate + fresh final check suite |

Each prepare/phase/check/finish operation is a regular Temporal Activity, not a
Temporal Local Activity. The Workflow performs no filesystem/network/model I/O.
It has no retry policy of its own. Activities have at most three delivery attempts
with bounded backoff; explicit runtime failures become non-retryable `SmoaBlocked`
errors. No nested model retry/fallback loop remains. The outcome `blocked` is a
completed orchestration decision, **not** task success; CLI exit status differs.

The worker allows one Activity at a time. A host-wide `flock`, per-run lock, owned
process groups and configured-port checks also protect local execution. Children
inherit leases, so a worker crash does not immediately free a live direct child's
slot. This does not control arbitrary daemonizing descendants. Host owners must
share a lock directory; `SMOA_LOCK_DIR` is for isolated tests, not parallel owners
of the same accelerator. Heartbeats prove worker liveness, not inference progress:
the inference idle/absolute timeout remains separate.

## Crash windows

| Interruption | Behavior |
|---|---|
| Before effects | Retry or fail validation; no accepted progress |
| Receipt durable, Temporal acknowledgement lost | Validate/reuse receipt; no duplicate model call |
| Effect incomplete, no receipt | Block, preserve files, explicit acknowledged reconciliation |
| Spawn begun, process identity unrecorded | Manual inspection required |
| Check suite incomplete | No check receipt; complete suite must run again |
| Candidate/artifact changes after checks | Reject stale evidence; no completion |
| Finalization incomplete | Full-chain verification and fresh final checks remain mandatory |

`CURRENT.md` contains a schema version, frozen spec/config, source HEAD, accepted
candidate fingerprint and ordered receipts. Each receipt has artifact hashes.
The candidate includes full-index Git diff, tracked index entries and untracked
content/modes. A check receipt binds its candidate and count to the frozen check
commands. The private tree/Git files and artifacts are fsynced before atomic
CURRENT replacement and directory fsync. Pending evidence is removed afterward.
Malformed JSON, duplicate keys, missing artifacts and incompatible specs block.
These are consistency checks, not authentication against the same OS user.

The source is cloned at prepare; HEAD is frozen and origin removed. No automatic
commit, push or cleanup is performed. Recovery is same-host/same-disk; automatic
migration to another worker's disk is outside this experiment. A lost disk needs
restoration of run artifacts and server history, not replay alone.

## Self-hosted deployment

Tested development stack: CLI 1.11.0, Server 1.33.0, Python SDK 1.38.0. Server and
SDK are open source; neither Temporal Cloud nor Kubernetes is required. Production
needs supported persistence/visibility databases, migrations, retention, backups
and restore tests, authentication/TLS, observability and worker versioning.
PostgreSQL can provide both database roles; a UI is optional. Do not copy the
development server's SQLite setup into a production architecture.

- [Server source and MIT license](https://github.com/temporalio/temporal/tree/v1.33.0)
- [Self-hosted deployment](https://docs.temporal.io/self-hosted-guide)
- [Python SDK](https://github.com/temporalio/sdk-python)
- [Workflow determinism and replay](https://docs.temporal.io/workflow-definition)
- [Activity execution](https://docs.temporal.io/activity-execution)
- [Retry policies](https://docs.temporal.io/encyclopedia/retry-policies)

Do not upgrade Workflow logic blindly while executions are open: retain a
compatible worker or use Temporal's supported versioning strategy, and replay
representative saved histories before deployment. Tests include replay, but
cannot prove compatibility with histories absent from the test set.

## Relation to the main Redis/Markdown proposal

Both designs preserve IPM, Filegnos, a single local inference owner and mandatory
external checks. Both need acceptance evidence and a policy for uncertain effects.
Temporal supplies durable scheduling, history, timers, cancellation requests and
inspection APIs. Redis supplies none of those workflow semantics automatically;
the main design must implement them.

The main proposal treats structured Markdown as durable truth and Redis as
reconstructible coordination/materialized state. Here, Temporal history owns
orchestration while Markdown proves local effects. Adding Redis to this branch
would duplicate coordination without removing the need for local evidence.
Redis is not a supported drop-in Temporal persistence database. Filegnos keeps
its independent existing index format in either design.

Temporal removes application orchestration code but adds server/database operation
and replay/versioning discipline. Redis/Markdown keeps a host-oriented deployment
while retaining more state-machine/recovery code in SMoA.
