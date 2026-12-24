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
combined number. The launcher prints a code before offering to replace an old
placeholder configuration. Supported runtime failures also carry a code.
Send the **last code from the attempt you want to diagnose**.

## Copyable support prompt

For a nonzero diagnostic, discovery, configuration diagnosis and supported runtime
errors also print a block between `BEGIN SMOA SUPPORT PROMPT` and
`END SMOA SUPPORT PROMPT`. Copy its contents into an assistant such as Unsloth,
then bring the JSON reply back to the assistant helping configure SMoA.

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

## Assistant setup before discovery

The first discovery menu also offers **3**, a setup prompt for an assistant with
local file access. This pauses before any scan or configuration write. It supplies
the SMoA source/interpreter, intended project directory and destination as path
data. It instructs the assistant to use installed models and existing local
provider routes, create a separate candidate through `discover --no-history`,
require a complete discovery report and `diagnose --strict`, and only then save
the requested configuration and report without replacing existing files.

History permission is separate. The assistant must request missing project
checks, ambiguous model/route choices or inaccessible facts, and must not install
engines, download weights or run inference. With no file tools, it must return
questions rather than claim to have saved a configuration. Rerun the launcher
with the explicit configuration path printed in the handoff; calibration still
verifies the operational setup before tasks run.

For a handoff without the interactive menu:

```sh
python3 smoa.py discover --assistant-setup --repo /path/to/project --out /path/to/new-mac.json
```

This mode cannot be combined with history options or `--inventory-only`. Unlike
the code-only error prompt, the setup prompt contains the supplied local paths.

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
