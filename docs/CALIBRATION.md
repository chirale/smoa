# Local inventory and first-run calibration

SMoA distinguishes a known model family, weights found on disk, a model advertised by a server, and a model successfully exercised. None of these states alone establishes general coding ability or suitability for an IPM role.

## Catalog and passive inventory

The bundled [models.toml](../models.toml) is a small, curated index of the model families used in the example, with aliases and illustrative weight formats and quantizations. Entries are identification hints, not compatibility certificates or benchmark rankings. The TOML reader uses Python 3.11's standard library.

`discover` and calibration use the [required Filegnos service](../README.md#required-filegnos-service) to inventory local weights. Discovery reuses enriched GGUF and safetensors configuration metadata when file identities match. It checks files and shard maps without loading tensor data, starting engines or downloading weights. Its report includes every discovered variant, including unmatched models. Unknown architecture or quantization stays unknown. Matching a catalog alias does not verify a weight variant.

The curated catalog, machine-specific inventory and measured calibration results are separate files. A discovered model does not rewrite the catalog or automatically replace a role assignment.

## Models outside the catalog

The catalog is optional identification vocabulary. Model family names do not restrict benchmark eligibility or assignments. Use any locally installed model that a supported engine can load, with an existing OpenCode route. An unfamiliar architecture still needs support in that engine.

For example, save this as `candidates.json`:

```json
{"profiles": {"local_candidate": {"engine": "dwarfstar"}}}
```

Then bind the local weights and provider route, using your actual paths and IDs:

```bash
smoa discover --config candidates.json --repo "$HOME/Developer/my-project" \
  --select local_candidate=/Volumes/Models/my-model.gguf \
  --route local_candidate=dwarfstar/my-server-model \
  --check "python3 -m pytest -q" --out candidates-local.json
smoa benchmark candidates-local.json --out /tmp/smoa-benchmark
```

No example models or role assignments are inherited from a custom template without `sequence`. Discovery reports `roles_assigned: false`; benchmark can still measure its profiles. Add a profile per engine/weight/quantization/context combination. Discovery also accepts `omlx` and `unsloth`; resolve its missing fields before benchmarking. Inventory entries without runnable profiles are not launched.

After measurement, the interactive menu proposes a sequence and lets you edit every phase, including selecting a different profile for review. Only an explicit final confirmation applies it. A model may serve every role, and the user's choices need not match the proposal. Each role result is evidence about a small fixture, not a general certificate of ability.

The output contains `role-results.md` with evidence, limitations and provisional choices. Confirmation also writes `role-selection.json` and a reusable `selected-config.json`. Only the phases in the selected cycle count are updated; assignments for later cycles, their profiles and all fallbacks are preserved in the saved copy. Matching calibration state is saved beside that copy, so choosing roles does not itself require another benchmark. The original configuration is preserved. To run the chosen mapping:

```bash
smoa run /tmp/smoa-benchmark/selected-config.json --prompt "Fix the failing export"
```

To review an existing local report and choose later, without starting inference:

```bash
smoa roles candidates-local.json --report /tmp/smoa-benchmark/calibration.json \
  --out /tmp/smoa-role-choice
```

An unattended benchmark writes its recommendations but never applies them. `--yes` authorizes measurement only. EOF or cancellation preserves the existing mapping. The [role guide](ROLE_GUIDE.md) describes useful capabilities independently of names, together with quantization, memory, context and measurement trade-offs.

## Consent and execution

The first interactive `run` offers calibration before the project task. Accepting allows sequential launches of configured profiles, loading local weights, short generation requests, and an OpenCode task in a synthetic repository. The menu also allows postponing or skipping calibration. Installation, discovery and help never launch this benchmark.

To request calibration explicitly:

```bash
smoa benchmark mac.json
smoa benchmark mac.json --yes
```

`--yes` explicitly authorizes unattended calibration. Without it, non-interactive execution never infers consent from piped text. `run --skip-calibration` bypasses the offer. No downloads or purchases are part of calibration. Existing occupied service ports stop startup; SMoA does not take ownership of other processes.

Results and the saved decision are local. Matching completed calibration is reused. Changes to the configuration, machine or tracked model/runtime files invalidate the matching result; an explicit `benchmark` can always request a new measurement. This is a practical cache, not a byte-for-byte proof that all runtime dependencies are unchanged.

For `mac.json`, the saved decision and fingerprint are in `mac.calibration.json` beside the configuration. The output directory contains `calibration.json` and one `calibration-N/` directory per selected profile, with logs and the synthetic repository. Saved `later` and `skip` choices suppress repeat offers for the same configuration; use `benchmark` to reconsider. A non-interactive `run` skips an unanswered offer without saving consent. `benchmark` exits unsuccessfully if any measured profile fails or remains unverified, retaining the report.

Optional limits in `mac.json` are in seconds, each from 1 to 600:

```json
{
  "calibration": {
    "load_timeout": 120,
    "request_timeout": 30,
    "agent_timeout": 120
  }
}
```

These are per-profile budgets, not a total duration estimate. Each profile makes up to four bounded HTTP requests (basic JSON plus Investigation, Plan and Review) and one OpenCode coding task. Calibration also allows up to 30 seconds for cooling, 10 seconds for external code checks and up to 30 seconds for configured shutdown grace, plus the supervisor's forced-stop handling. It does not retry failed generation. A request timeout stops further inference on that service before cleanup. All complete configured candidate profiles are calibrated, including those without a role assignment. Unused `CHANGE_…` drafts are omitted; other installed models remain inventory entries until configured.

## Metal scope

Real `run`, `probe` and `benchmark` commands require macOS on Apple Silicon. Profiles target `"backend": "metal"` in `mac.json`, and the supervisor also checks runtime evidence before inference. A configured backend alone is insufficient. Recognized engine log evidence must show actual Metal use; merely reporting an available GPU is insufficient. Explicit backend/device metadata counts only for the exact model reported as loaded.

Recognized logs include DwarfStar's selected context-buffer backend and Studio's llama.cpp Metal model buffer together with positive GPU layer offload. These follow the [DwarfStar server](https://github.com/antirez/ds4/blob/main/ds4_server.c) and [llama.cpp model loader](https://github.com/ggml-org/llama.cpp/blob/master/src/llama-model.cpp). An oMLX version that exposes no recognized runtime evidence remains unverified; its name or use of MLX alone does not bypass this check.

Unknown evidence is not silently treated as Metal. A backend that cannot be verified blocks ordinary execution and is recorded as unsuccessful calibration. This includes engine versions that provide no recognized device evidence. A failed check is a compatibility limitation to investigate, not proof that the engine cannot run on Metal. Offline demos and simulated tests remain available on POSIX test systems.

Restricting execution to Metal does not make different chips, quantizations, context lengths or decoding methods equivalent. Keep those variables fixed when comparing results. Calibration does not estimate joules from elapsed time or thermal pressure.

## Reading the measurements

Calibration exercises basic generation, structured Investigation/Plan/Review cases, and a small code change through OpenCode with deterministic checks. The role cases ask for observable answers and actions against a known fixture. The code check requires its assertions to finish and rejects changes made while running the checks. It records startup/loading separately from request or client duration, and stores the server's model inventory when available. Model listings may describe advertised models rather than resident weights; preserve that distinction when interpreting them. Engine version is recorded from an optional profile `engine_version`; missing versions remain unknown. Compare pinned versions rather than assuming an unchanged launcher means every dependency is unchanged.

Each profile is measured with bounded work and stopped before the next profile. Partial results survive failures. Failure to stop a managed service aborts further launches. Missing metrics remain unknown, and a failed capability check does not become a positive score merely because the HTTP request succeeded.

These are smoke tests on fixed examples. They do not rank reasoning ability, certify all tool calls, or demonstrate that two cycles outperform one. For that comparison, run a fixed set of project tasks with `--cycles 1`, `--cycles 2` and any other chosen count, holding models and settings constant. Compare final correctness, regressions, total duration, retries and startup overhead across repeated runs. Test failures after the final selected cycle block completion for every cycle count.

The clone and synthetic repository isolate files, not operating-system processes. The existing OpenCode permissions and trust requirements still apply. The test suite uses simulated engines; actual loading, backend evidence and quality need validation on the intended Mac and pinned engine versions.

## Sharing a result through GitHub

After a completed local calibration, SMoA creates two additional files and prints a
copyable contribution prompt:

- `calibration-share.json`: the portable report, built from an explicit list of
  public comparison fields and measured outcomes.
- `calibration-github-prompt.md`: instructions containing the **entire portable
  JSON file**, including its content digest. No attachment or local path is needed.

Copy the whole prompt into an assistant on another machine, or capture all of it in
screenshots. The prompt asks the receiving assistant to validate the JSON and its
digest, then prepare a contribution to SMoA's `calibrations/` directory. Missing or
misread characters from a photo must not be reconstructed by guessing. The digest
detects transcription mistakes; it does not authenticate the contributor or prove
that the measurements are accurate.

The portable file excludes hostname, local paths, profile aliases, raw service
model IDs, credentials, launch commands, prompts and logs. Public model repository
identifiers and revisions are included only when explicitly configured. Review the
portable file before sharing it. The original `calibration.json` stays private and
is not embedded in the contribution prompt. SMoA does not upload anything or open a
GitHub issue or pull request itself.

## Reusing shared calibration references

On a later `run`, SMoA checks the locally available [calibrations](../calibrations/README.md)
before offering a new measurement. The installed bundle includes reviewed JSON files
from that directory. Set top-level `calibration_catalog` to another local directory
to use an explicitly selected collection; no GitHub request or download is made.

A match requires complete hardware and software identifiers: Apple hardware model,
chip, CPU/GPU core counts, RAM, architecture and OS release, plus the same protocol,
calibration limits and all configured candidate profiles. Each profile must identify its public
`model_repository`, immutable `model_revision`, `engine_version`, `opencode_version`,
effective context length, weight format, quantization and recognized runtime options.
Unknown fields, unsupported options, failed checks or ambiguous/conflicting records
prevent automatic reuse. Model and software versions are declarations supplied in
the profile; the tool does not infer a pinned revision from a filename or certify
that the local files correspond to that declaration.

An accepted match skips the expensive calibration and writes
`calibration-reference.json`. The local state is labeled `shared_reference`, with
`locally_measured: false` and the source record. No role assignments or launch commands
are imported. Model loading, identity and Metal checks still run on this machine, and
project acceptance checks remain mandatory. Use `benchmark` to obtain a new local
measurement instead. Existing saved local decisions and `--skip-calibration` take
precedence over shared lookup.
