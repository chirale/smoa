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

## Local setup and repair

Run the [launcher for your system](../README.md#guided-installation) from
the Git project you want to configure. Enter or no stops before any download.
The terminal shows the proposed Filegnos directories and database before a
scan. See the [Filegnos guide](FILEGNOS.md) for missing clients, service
failures, empty indexes and partial coverage. On Linux and on Intel Macs,
setup ends after the CLI installation and inventory.

If installation stops at a conflicting CLI, inspect the reported files.
You can run `python3 -B smoa.py prepare-setup` from a checkout to skip CLI
installation. Unknown or locally modified programs are preserved.

### Configure or repair an Apple Silicon profile

`prepare-setup` uses the current project or `--repo PATH`. The automatic
path excludes shell history and the recursive search of your home. It
keeps only unique, exact bindings between complete local weights and local
OpenCode routes. If two IDs differ, verify the pairing before explicitly
binding both sides with `--select` and `--route`. See the
[setup options and example](../tools/SETUP.md).

Uninstall leaves the profile and report in place. If setup reports an
incomplete draft, rerun the current launcher from your project. It validates
a new configuration from current inventory and displays the previous and
proposed profiles. Approving replacement saves private backups of both
files. The new configuration can omit old selections or launch options.
Declining preserves the draft and prints a command with a free output path.

For unattended use, `prepare-setup --replace-draft` authorizes this rebuild
only for a recognized incomplete discovery pair. A valid setup stays intact.
Unmatched or unknown files and concurrent edits prevent replacement. To make
a separate backup, use `python3 smoa.py backup-setup /path/to/mac.json`.

Inspect `binary_candidates`, `executable_search_truncated` and `omitted` in
`discover --inventory-only --summary --no-home-search --no-history`.
`installations.omlx` distinguishes the wrapper from its target. A
`missing_mount_target` under `/Volumes` means the CLI cannot currently
be used. See [mounted applications](../tools/SETUP.md#commands-in-path-and-mounted-applications).

For manual repair, generate a fresh candidate and report. Check the
diagnostic code and missing fields before requesting replacement.

```sh
python3 smoa.py discover --json --summary --no-home-search --no-history --repo /path/to/project --config template.json --out candidate.json
python3 smoa.py validate-setup candidate.json --report candidate.discovery.json --json --defer-auth
python3 smoa.py publish-setup candidate.json --report candidate.discovery.json --out /path/to/mac.json --replace-existing --defer-auth
```

`--summary` bounds stdout while preserving full candidate reports on disk.
Check omission counts before concluding a required file or route is missing.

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
are refused.

When setup succeeds, run the printed `serve --config CONFIG` command to
start a server. An incomplete profile returns status 1. The inventory and
any installed CLI remain available for diagnosis.

`serve` in a terminal lists the saved profiles and asks you to choose one,
even when only one is configured. Press Enter to cancel. If only oMLX is
numbered, check the [other detected engines](#detected-engines-without-profiles).
An explicit engine or profile skips the menu when it has a single match.
Without a terminal, SMoA requires exactly one match.

SMoA prompts for missing or rejected credentials as needed. A successful new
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

### Detected engines without profiles

Run `smoa serve --list` or `smoa serve --list --config FILE` to inspect the menu
without a prompt, authentication or server startup. The numbered entries come
from the selected configuration. The other entries use the existing Filegnos
index, local command lookup and the companion discovery report when available.
If Filegnos is unavailable, the list warns that the results are partial.
Listing never starts a scan or changes the configuration.

| What the menu reports | How to complete setup |
| --- | --- |
| No usable server or several candidates | Choose the server with `--bin ENGINE=PATH`. DwarfStar requires `ds4-server`. |
| No recognized local route | Configure a local OpenCode provider whose name identifies the engine and whose models include the server ID. Use `--opencode-config FILE` for a custom configuration. |
| No complete weights in the index | Check the download and add `--scan MODEL_DIR` to index the directory. |
| No exact match or several matches | Verify the model variant. Bind the weights and route with [matching profile names](../tools/SETUP.md#configure-a-project-on-apple-silicon) on `--select` and `--route`. Explicit selections limit the new file to the requested profiles. |
| An exact match is available | Run the suggested `prepare-setup` command with a fresh `--out` path. Setup preserves a valid existing configuration. |
| Inventory only | SMoA can identify the program but has no managed server support for it. |

Use the printed `serve --config` command after setup succeeds. The menu checks
current local matches. It cannot reconstruct why an earlier setup skipped a model.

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
