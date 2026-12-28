# Numeric diagnostics

When setup finds problems, SMoA prints a line such as:

```text
SMoA diagnostic code: 1008392832 (share only this number)
```

You can share just **1008392832**. This example means ambiguous model weights,
an unavailable OpenCode credential, and an affected oMLX profile. The number
contains fixed categories only: no paths, usernames, model names, API keys or
hashes of private data. The same combination always produces the same number,
regardless of order or duplicate occurrences.

Decode a number locally:

```sh
python3 smoa.py decode 1008392832
```

Inspect an existing configuration without starting services or reading history:

```sh
python3 smoa.py diagnose ~/.config/smoa/mac.json
```

Add `--strict` when a tool needs an exit status: zero means these static checks
passed; status 1 means gaps remain. This does not start inference or verify Metal.

Discovery records `diagnostic_code` and `issues` in its JSON report and prints the
combined number. The independent `launcher-check` command shows findings for a
saved configuration. Supported runtime failures also carry a code.
Send the **last code from the attempt you want to diagnose**.

## Copyable support prompt

The legacy text output of discovery, configuration diagnosis and supported runtime
errors includes a block between `BEGIN SMOA SUPPORT PROMPT` and
`END SMOA SUPPORT PROMPT` for nonzero codes. It is an optional way to collect facts
for someone investigating an error. It does not configure SMoA. `install_prompt.zsh`
uses the actionable [assistant setup prompt](#assistant-setup-and-repair).
The independent check and setup-prompt commands do not emit this support block.
Assistant-driven `discover --json` also omits it.

Generate just that prompt for an earlier code, without reading local files:

```sh
python3 smoa.py decode 1020973890 --prompt
```

On macOS, append `| pbcopy` to copy it to the clipboard. The installed command
also supports `smoa decode 1020973890 --prompt`.

The prompt asks only questions relevant to the decoded categories. For example,
`1020973890` asks for the project's verification command, installed weight paths
and variants, matching local OpenCode routes, and credential source/presence.
Unsloth and DwarfStar are affected-engine context; the code does not say which
individual problem belongs to which profile.

An assistant with local tools is asked to inspect narrowly and read-only. Without
access, it must report unknowns and ask for the smallest missing facts or checks.
It must not invent paths, execute history, start servers, modify configuration or
request API keys, full configurations, environment dumps, history or full logs.

Replies use `schema: "smoa-support-v1"`, `smoa_diagnostic_code`, an `answers` object
keyed by diagnostic category (each with `value` and `source`), and a
`missing_information` list. Unknown values stay `null`. Review the reply before
sharing it: it can include local paths and model names even though the generated
prompt contains only fixed questions and the code. SMoA does not automatically
apply an assistant's JSON reply as configuration. Code **0** produces no error
prompt; unknown diagnostic versions or flags are rejected.

## Assistant setup and repair

Run the [launcher for your system](../README.md#guided-installation) with
no arguments. **No** or **Enter** exits before any changes. **Yes** prepares
Python and SMoA, then checks the installed CLI. If the launcher reports a
mismatch, follow the [update and recovery guide](../README.md#update-uninstall-or-restore-the-cli).
The launcher leaves the installed command and its files in place.

The next step installs Filegnos if needed and connects to the local service,
starting it if necessary. The launcher shows indexed AI applications and models
in the terminal and offers to copy only the prompt. It does not scan new
directories, ask for credentials or start inference.

Paste the prompt into an assistant with filesystem and terminal tools. The
assistant checks preparation and uses the existing index. If the inventory
is empty or incomplete, choose which directories to index. See the
[Filegnos guide](FILEGNOS.md) for missing clients, service failures and
coverage gaps. On Linux and on Macs running an x86 interpreter, setup ends
with an inventory. If Filegnos is incompatible, follow the
[terminal recovery steps](FILEGNOS.md#recover-an-incompatible-installation).

### Configure or repair an Apple Silicon profile

The assistant uses the original working directory, absolute command and
configuration paths, and the [local setup tools guide](../tools/SETUP.md).
After preparing Filegnos, it creates private backups of any existing
configuration and companion report. For `mac.json`, names are `mac.json.bck`, `mac.json.1.bck`,
`mac.json.2.bck`, and so on; report backups follow the same convention. Existing
backups are never overwritten. Missing files need no backup, and an unreadable or
unsafe existing destination must be resolved before modification.

```sh
python3 smoa.py backup-setup /path/to/mac.json
```

The assistant proposes profiles from local evidence and proceeds with unambiguous
matches. Unused examples and placeholders in a draft require no decision.
The assistant preserves explicit choices and groups unresolved associations and
specific permissions in one request. The hosting model can differ from SMoA's
selected models and stays running during setup. Mounted DMGs, GUI launchers and
persistent server CLIs must be distinguished using local evidence.

PATH command inventory does not depend on OpenCode routes. The prompt preserves
the originating terminal's directories using `--path-dir`; `--command NAME`
performs a focused lookup even when the broad scan is truncated. An unfamiliar
command is recorded without assuming it is a supported inference engine.
`installations.omlx` distinguishes a found wrapper from its target's availability.
`missing_mount_target` identifies a missing target under `/Volumes`, with the
required mountpoint; it does not guess the image filename or prove that the
volume itself is absent. See the [mount and command guide](../tools/SETUP.md#commands-in-path-and-mounted-applications).

Use fresh templates/candidates/reports for each attempt. Discovery's JSON mode
provides structured output without terminal menus or a second support prompt;
pass explicit selections and a documented project check as needed:

```sh
python3 smoa.py discover --json --summary --no-home-search --no-history --repo /path/to/project --config template.json --out candidate.json
python3 smoa.py validate-setup candidate.json --report candidate.discovery.json --json --defer-auth
python3 smoa.py publish-setup candidate.json --report candidate.discovery.json --out /path/to/mac.json --replace-existing --defer-auth
```

The prompt reads the short local utilities guide first, reuses unchanged findings
and limits correction attempts. `--summary` bounds stdout while preserving full
candidate reports on disk; omitted-item counts identify when a targeted read is
needed. Only a structural fact that prevents safe publication requires a focused
question. Authentication choices are not repeated in chat.
Selected engines and checks cannot be silently removed to pass validation.

Validation returns `valid`, `diagnostic_code`, `issues`, per-profile `findings`,
`warnings`, `needs_user_input` and `runtime_verified: false`; exit status is 0 for
a valid static setup or 1 for errors. It rereads executable/weight availability,
local routes and credential references, and checks configuration/report bindings.
Neither commands, inference, project checks nor history are executed. This is
stronger than `diagnose --strict`, which remains a lightweight configuration check.
With `--defer-auth`, credential reference structure is still validated but secret
availability is left to `serve`. `deferred_auth` lists the affected profile indices;
an internally consistent report incomplete solely for authentication can be
published while retaining `configured:false`. Paths, model bindings, routes and
malformed references cannot be deferred. Omitting the flag keeps strict validation.

Publication revalidates fresh and writes private files. `--replace-existing`
backs up the current configuration and report using the next available `.bck`
names before replacing them; it can repair malformed or incomplete files as well
as update a completed configuration. Without a replacement flag, occupied targets
are refused. The legacy `--replace-scaffold` flag remains limited to a verified
awaiting-agent scaffold pair. Resolve any publication failure before continuing.

If the CLI is absent after a manual uninstall and the prompt includes
`reinstall_argv`, the assistant asks for separate approval after publication.
A fresh install rechecks the published profile and report and requires vacant
paths. The final reply contains only the exact command `serve --config CONFIG`,
with absolute interpreter, source and configuration paths. The assistant
never starts inference itself or ends with an authentication questionnaire.

Shell history stays off unless separately authorized for a specific blocker.
The assistant reuses checks verified for the same project or finds them in
project documentation, CI or discovery. It requests a command only if none can
be established. It must not install engines, download weights or start
additional inference. Without file tools, it
must explain that setup cannot be completed in that environment and must not claim
to have saved a configuration. Keep its inference server running during setup
and stop it only when ready for SMoA calibration. Rerunning `install_prompt.zsh`
prepares another setup prompt; it does not continue into calibration or a task.

`serve [ENGINE_OR_PROFILE]` loads the saved configuration and asks only for an
ambiguous service selection or missing/rejected credentials. A successful new
authentication choice updates only references in the configuration, with a
numbered backup; personal keys stay in Keychain. A launched server runs in the
foreground with its PID displayed. Ctrl+C or SIGTERM stops its owned process
group. An existing service is checked without starting or stopping processes.
`ds` aliases DwarfStar; `splash` requires an existing oMLX model configuration
explicitly selecting the Splash external engine.

Optional commands can freshly validate the saved configuration, report and
local dependencies and display the machine/model card. For unassigned roles,
follow that static check with a benchmark and confirm or change the proposed
mapping in the terminal:

```sh
python3 smoa.py launcher-check /path/to/mac.json
python3 smoa.py benchmark /path/to/mac.json
# Use the path printed as "Confirmed configuration" after role confirmation:
python3 smoa.py run /path/to/selected-config.json
```

`launcher-check` exits with status 0 for a valid static setup or 1 for findings. `--quiet`
suppresses output. `--report-for ORIGINAL` validates a saved selected configuration
against the discovery report belonging to the original configuration. Static
validation does not start inference or prove runtime Metal use.

`benchmark` asks before starting calibration. Without `--out`, benchmark and run
create a fresh working directory and print its location. Confirming the mapping
creates `selected-config.json` there; declining confirmation leaves the roles
unchanged and creates no selected configuration. A setup with `sequence={}` needs
that role assignment before `run`. Reuse the confirmed file for later tasks, or
invoke `benchmark` explicitly for a new calibration.

For a handoff without the interactive menu:

```sh
python3 smoa.py setup-prompt --repo /path/to/project --out /path/to/mac.json --launcher /absolute/path/install_prompt.zsh
```

This command prints and copies the prompt without discovery or configuration
creation. `--launcher` records the originating setup script as context. Unlike the
code-only support prompt, it contains supplied local paths.
On Apple Silicon, `discover --assistant-setup` creates or reuses a private
scaffold and prints the setup prompt. That legacy option cannot be combined with
history options or `--inventory-only`; `install_prompt.zsh` does not use it.

## Limits of the code

An existing placeholder file does not reveal whether weights were missing or
ambiguous when it was created. `diagnose` reports unresolved placeholders; a new
discovery distinguishes those cases from its actual candidates. History flags
are not reconstructed from an old configuration. `diagnose` checks configuration
fields and credential availability; it does not rescan model weights or probe
service ports. History flags
are context added only when history was authorized and another setup problem
was found. Affected-engine flags do not assign each problem to a specific profile
when several profiles are involved. A generic runtime failure may still require
the local error details; its code does not invent an exact cause.

Code **0** means these checks found no issues, not that inference or Metal has
been verified. These numbers are diagnostic data, **not process exit statuses**.

## Stable version-1 format

For a nonempty combination, the code is `1000000000 + sum(distinct flags)`.
Version-1 flags must never be reordered or reused. Unknown versions or bits are
rejected instead of being silently interpreted. The decoder also prints the
suggested action for each category.

| Flag | Category | Meaning |
| ---: | --- | --- |
| 1 | `repository_missing` | Git repository is not configured |
| 2 | `checks_missing` | Project check command is not configured |
| 4 | `opencode_missing` | OpenCode executable was not found |
| 8 | `unsloth_missing` | Unsloth executable was not found |
| 16 | `omlx_missing` | oMLX executable was not found |
| 32 | `dwarfstar_missing` | DwarfStar executable was not found |
| 64 | `weights_missing` | No matching complete weights |
| 128 | `weights_ambiguous` | Multiple weight variants match |
| 256 | `route_missing` | No matching local OpenCode route |
| 512 | `route_ambiguous` | Multiple local routes match |
| 1024 | `pair_unconfirmed` | Weight/route identifiers need confirmation |
| 2048 | `env_missing` | Required environment variable unavailable |
| 4096 | `credential_unavailable` | Credential unavailable or invalid |
| 8192 | `history_missing` | Authorized history files not found |
| 16384 | `history_unrecognized` | No supported launches found in history |
| 32768 | `placeholders` | Configuration contains unresolved placeholders |
| 65536 | `config_missing` | Configuration file missing |
| 131072 | `config_invalid` | Invalid or unreadable configuration |
| 262144 | `unsupported_host` | Host cannot run real inference |
| 524288 | `port_in_use` | Configured port already in use |
| 1048576 | `runtime_failure` | Other runtime failure; consult local details |
| 2097152 | `calibration_failed` | Calibration has unsuccessful profiles |
| 4194304 | `unsloth_affected` | An Unsloth profile is affected |
| 8388608 | `omlx_affected` | An oMLX profile is affected |
| 16777216 | `dwarfstar_affected` | A DwarfStar profile is affected |
