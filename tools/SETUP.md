# Local setup utilities

Run these commands in the SMoA checkout. Only the standalone launchers
require a terminal. The installed `smoa` command can replace `python3 -B smoa.py`.

## First run

```sh
python3 -B smoa.py prepare-setup --install-cli --repo "$HOME/Developer/my-project"
```

SMoA prepares the Filegnos client and service and continues in the selected
Python environment. Review the proposed directories and database. Press
Enter to keep the current index. The inventory shows executables, model
files and candidate engines by format. No model is started. On Linux and
Intel Macs the procedure ends here. On native Apple Silicon the next step
resolves profiles using the local project and OpenCode configuration.

| Option | Effect |
| --- | --- |
| `--install-cli` | Install or update the per-user command. Omit it to run entirely from this checkout. |
| `--inventory-only` | Skip profile generation on every platform. |
| `--no-scan` | Read the existing Filegnos index without proposing directories. |
| `--scan DIR` | Index or refresh only the specified directories. Repeat for more paths. |
| `--filegnos-db PATH` | Identify the database of a running service. Required for unattended scans of a reused empty index. |
| `--repo DIR` | Use this Git project. Otherwise setup uses the current directory. |
| `--check COMMAND` | Save a project check without running it. Repeat for multiple checks. |
| `--bin SERVICE=PATH` | Choose the executable for `opencode`, `dwarfstar`, `omlx` or `unsloth`. |
| `--opencode-config PATH` | Supply a local JSON or JSONC configuration instead of the default files. |
| `--select PROFILE=PATH` | Choose a GGUF file or an indexed safetensors directory. |
| `--route PROFILE=PROVIDER/MODEL` | Choose an existing local route. |
| `--out CONFIG` | Write to a different configuration and companion report. |
| `--replace-draft` | Authorize a validated rebuild and private backups of a recognized incomplete draft. |

For a custom location, see [Filegnos scans and exclusions](../docs/FILEGNOS.md#empty-incomplete-or-outdated-indexes).
`inventory --json` reads all current indexed matches. A format match leaves
device, architecture and runtime support unverified. Incomplete downloads,
projectors, adapters and Ollama store blobs cannot be selected as standalone weights.

## Configure a project on Apple Silicon

Setup requires a Git project, a check command, OpenCode and at least one
server with matching complete weights and a local route. It reuses checks
from a recognized draft for the same project and can detect pytest or a
documented unittest invocation. If needed, supply `--check`. Commands are
stored as argument lists. Shell operators are unsupported.

Automatic selection requires one exact match. For example, a GGUF named
`NemoChonk-Nano-Preview.gguf` and a route named `mistral-5-nano-reasoner`
do not establish that the same variant will be served. After verifying
the mapping yourself, supply both selections. Replace the sample paths,
provider name and project check with your own.

```sh
python3 -B smoa.py prepare-setup --no-scan \
    --repo "$HOME/Developer/my-project" --check "python3 -m pytest -q" \
    --bin "dwarfstar=$HOME/AI/ds4-nano-best/ds4-server" \
    --select "D_M5N=$HOME/AI/ds4-nano-best/gguf/NemoChonk-Nano-Preview.gguf" \
    --route "D_M5N=dwarfstar/mistral-5-nano-reasoner"
```

Explicit selections restrict the profile set to the requested aliases.
Repeat them for additional profiles. With no explicit selections, a
verified profile can be published even when other examples are unavailable.
A missing or ambiguous match produces directions in the terminal.

The default target is `~/.config/smoa/mac.json` with `mac.discovery.json`
beside it. Setup preserves a valid pair, even when repeated with new
options. Use a fresh `--out` to change a selection or configure a different
project.

Uninstall keeps both files. When a previous discovery left a draft,
setup builds a fresh profile set from current Filegnos and OpenCode data.
It can reuse project checks. Old model choices and launch options stay
in the backups. The terminal shows the old and new profile names and
asks for permission to replace the draft after static validation.
Press Enter to keep both files untouched. The suggested retry uses
an available output name.

For unattended recovery from the same project, run
`smoa prepare-setup --no-scan --replace-draft` with an up-to-date index.
The option skips only the draft question. Setup validates the candidate,
saves private numbered backups and prints their paths. Concurrent changes,
unknown files and orphaned reports block replacement. See the
[validation and publication commands](../docs/DIAGNOSTICS.md#configure-or-repair-an-apple-silicon-profile)
for manual repairs.

A profile failure returns exit status 1. You can still use the CLI and
inventory. With a valid profile, setup displays the exact `serve` command.
It defers credentials to the runtime and leaves role assignment to
`benchmark`. Neither inference nor calibration starts during installation.

## Commands in PATH and mounted applications

Explicit executable paths and ordinary command lookup take priority over
unique indexed fallbacks. SMoA prefers `~/.opencode/bin/opencode` when
present. DwarfStar needs `ds4-server`. The `ds4` client and `ds4-agent`
cannot replace it. To inspect command resolution, use the following.

```sh
python3 -B smoa.py discover --inventory-only --summary --no-history \
    --no-home-search --command ds4-server --command omlx
```

Inspect `binary_candidates`, `installations.omlx` and `omitted`. A wrapper
may point into a missing `/Volumes` directory. Select an available CLI
with `--bin omlx=PATH` or make the required volume available yourself.
Setup never attaches disk images, executes discovered commands, reads
shell history or starts inference. Shell aliases and functions stay in the
original shell. To inspect them in zsh, use `whence -w -- NAME` and
`whence -p -- NAME`.

## Existing installations

A conflicting CLI stops installation before Filegnos preparation.
Review `sh ./uninstall.sh --dry-run` from a separate checkout if the
reported program belongs to SMoA. Filegnos recovery is independent and
requires its own terminal confirmation. To reinstall from a published
profile after a manual uninstall, use
`install --from-setup CONFIG --confirm-reinstall`. This rechecks the
configuration and report, and requires vacant program and command paths.
