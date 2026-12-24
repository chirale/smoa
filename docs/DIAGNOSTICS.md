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

Discovery records `diagnostic_code` and `issues` in its JSON report and prints the
combined number. The launcher prints a code before offering to replace an old
placeholder configuration. Supported runtime failures also carry a code.
Send the **last code from the attempt you want to diagnose**.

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
