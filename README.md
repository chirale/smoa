# SMoA 0.4 · Serial Mixture of Agents

Released under the [MIT license](LICENSE).

**Give SMoA a task once and come back to a checked result or a recorded blocker.** It runs a configurable number of Investigation, Plan, and Make cycles in a private Git clone, with **two cycles by default**. Each cycle after the first reviews the preceding change and test results automatically. No operator is needed between phases unless you request a review.

The Python supervisor runs one managed model at a time. It watches OpenCode for progress, limits the context passed between sessions, monitors thermal pressure on macOS and recovers from common inference failures. Its goal is to finish the task at a sustainable speed without leaving a stalled client holding the machine indefinitely.

See the [model and environment guide](docs/MODELS.md) for example assignments and the [inference architecture guide](docs/ARCHITECTURE.md) for energy and power measurements across engines and weight formats on Apple Silicon.

## See how it works

### First time: find your models, then choose their jobs

![First setup: find installed models, complete their configuration, choose whether to benchmark, and confirm or change the suggested roles.](docs/first-run.svg)

SMoA supports Linux and macOS. On both systems, setup lists AI applications and model files from your existing [Filegnos index](#required-filegnos-service) without running them. On an Apple Silicon Mac, you can then configure the supported engines and authorize a short benchmark. SMoA suggests which model could investigate, plan, make changes or review them. **You confirm or change every assignment.** Models outside the example catalog are welcome when a supported engine can run them. With an existing complete setup, calibration can be postponed or skipped.

### After setup: one request, a change you can inspect

![After setup: give a task, work in a separate Git clone, understand, plan and edit, review in a fresh second cycle, then return changes with test results or a recorded blocker.](docs/after-calibration.svg)

Your chosen models work one at a time. The default second cycle takes a fresh look at the changes and test results, then makes any justified corrections. The final checks determine whether SMoA returns a completed run or a blocker to investigate. You receive the working clone, the diff and the evidence to review; applying the result to your project is your decision. Choose one cycle or a different count when that suits the task.

Use the saved `selected-config.json` to reuse your chosen assignments. Interactive runs let you review those choices again before work starts; the [calibration guide](docs/CALIBRATION.md#models-outside-the-catalog) shows the command.

**Want to see it before setting up models?** [Try the self-contained demo](#quick-demo): it uses simulated services and a small bug that needs a second look. Real model inference currently runs on Apple Silicon Macs with Metal.

## Where SMoA fits

SMoA is an orchestration harness for serial local coding agents: its supervisor prescribes the outer procedure, while OpenCode chooses tool actions inside each phase. The [landscape analysis](docs/LANDSCAPE.md) compares named modes of Hermes, Unsloth Studio, OpenCode, Aider and OpenHands along three axes: scope, control and knowledge continuity. It includes a [3D figure](docs/landscape.svg), an [offline interactive map](docs/landscape.html), primary sources and a proposal for measuring whether extra review cycles justify their cost. The positions describe architecture, not performance or quality scores.

## Guided installation

### Find local AI applications and models

From a current SMoA checkout, run the launcher for your system in an interactive terminal. Each script takes **no arguments**. To work on another project, open a terminal there and use the absolute path to the launcher.

| System | From the checkout | Guided result |
| --- | --- | --- |
| Linux | [`sh ./install_prompt.sh`](install_prompt.sh) | Local inventory and a prompt to fill any gaps |
| macOS | [`zsh ./install_prompt.zsh`](install_prompt.zsh) | Local inventory, plus profile setup on Apple Silicon |

**Answer yes to the first question** to prepare SMoA and [Filegnos](https://github.com/chirale/filegnos), start the local index service if needed and search its existing index. Press **Enter** or answer **no** to exit before any downloads or changes. The launcher asks for no credentials.

1. The launcher uses Python 3.11+ from your environment when available. Installing a missing client also requires Python’s `venv` and `ensurepip` modules. If the interpreter lacks the required support, the launcher uses [uv](https://docs.astral.sh/uv/getting-started/installation/) to install Python 3.14, installing uv if necessary. A standalone launcher uses Git to fetch SMoA into `~/.cache/smoa/launcher-source-v16/` once. A launcher beside `smoa.py` always uses that checkout.
2. Before preparing Filegnos, the launcher checks the installed `smoa` command and program. It leaves them in place. If it reports a conflict, follow the [CLI recovery instructions](#update-uninstall-or-restore-the-cli). Older launcher caches alone never require a reinstall.
3. SMoA reuses a compatible Filegnos client and service. If the client is missing, it installs Filegnos in a per-user virtual environment. If the index or service version is uncertain or incompatible, the terminal offers [a separate backup and clean reinstall](docs/FILEGNOS.md#recover-an-incompatible-installation) before setup continues. It checks the service and lists up to 20 applications and 20 models. **Setup does not scan new directories or request background enrichment.** If Filegnos reports zero indexed directories, [choose directories to index](#add-or-refresh-approved-directories).
4. SMoA displays **one prompt** and asks whether to copy it. Press **c** to copy the displayed prompt, or **n** or **Enter** to leave the clipboard unchanged. The inventory stays in the terminal. If clipboard access fails, copy the text between the prompt markers.

Review the local paths and commands, then paste the prompt into a trusted assistant with local filesystem and command access. **If the chat turns the prompt into an attachment**, you can add a message in your own language before sending it. The launcher shows this example after copying and keeps it out of the clipboard.

> Please run the attached SMoA steps on this computer and ask for confirmation where indicated.

The assistant checks Filegnos again and uses the Python interpreter returned by `filegnos-prepare`. It reuses indexed results and asks before indexing additional application or model directories. On Linux and on Macs running an x86 interpreter, it reports candidates, locations and coverage gaps, then stops without writing a Metal profile. **Managed inference requires macOS on Apple Silicon with Metal.** Inference engines, models and OpenCode remain separate installations.

Each launcher also works as a standalone download. If you saved an older standalone script, download it again to use the v16 cache with the updated setup prompt. The launcher leaves earlier caches in place. For example, on macOS you can save the script and run it from your project directory.

```zsh
curl -fL https://raw.githubusercontent.com/chirale/smoa/master/install_prompt.zsh -o "$HOME/install_prompt.zsh"
zsh "$HOME/install_prompt.zsh"
```

### Required Filegnos service

The [Filegnos v1 client](https://github.com/chirale/filegnos/blob/master/docs/api.md) uses the local socket at `~/.filegnos/run/index.sock`. Inventory, profile discovery and real model runs require Filegnos. Help, `setup-prompt` and the self-contained demo work without it.

To prepare Filegnos separately, run these commands from the checkout with Python 3.11 or later.

```sh
python3 -B smoa.py filegnos-prepare
python3 -B smoa.py filegnos-check
python3 -B smoa.py inventory
python3 -B smoa.py inventory --json --summary
```

- **`filegnos-prepare`** returns JSON with `python`, `installed`, `service` and `indexed_roots`. It can install the client under `~/.local/share/smoa/filegnos-venv/` and start `filegnos serve --enrich-batch 0` in the background. A compatible service keeps its settings. If preparation offers [recovery](docs/FILEGNOS.md#recover-an-incompatible-installation), press **Enter** to cancel. Typing **REINSTALL** authorizes a private backup and a fresh installation with an empty index. SMoA refuses to archive a live endpoint.
- **`filegnos-check`** tests the client connection and API version. A successful check alone says nothing about index coverage. If a read-only command cannot reach Filegnos, SMoA offers a recovery prompt. Noninteractive callers receive it on stderr with exit status 1.
- **`inventory`** searches across the existing index, including locations outside PATH and conventional model directories. It needs no OpenCode configuration, profile, credentials or shell history. It checks file identities without executing candidates, starting inference or loading tensors. Use `--json` for all results or add `--summary` for up to 20 applications and 20 models, totals and omission counts.

The inventory distinguishes servers, clients, command-line tools and helper programs. For example, DwarfStar's `ds4-server` can serve a model, while `ds4` is an interactive client. It also recognizes candidates for Ollama, llama.cpp, vLLM and MLX LM. A listed application may be unavailable for managed inference. SMoA groups split GGUF weights, checks safetensors directories and can display manifest-linked Ollama weights by tag for inventory only. Reused metadata is counted in `filegnos.metadata_reused`. Missing or stale evidence can require bounded reads of headers, configurations or shard maps. See the [model inventory benchmark](docs/FILEGNOS.md).

#### Add or refresh approved directories

Check `filegnos.checkpoint_count` and `filegnos.coverage_gaps` in `inventory --json` before concluding that an application or model is missing. Automatic inventory keeps results from covered locations. An index can miss newly installed applications and nested model files until Filegnos rescans. If a scan changes the index during a query, repeat the inventory after it finishes.

**Choose each directory explicitly.** Use the exact `python` path returned by `filegnos-prepare` for Filegnos commands. These examples assume the default Filegnos database. If you already serve another database, pass its `--db PATH` before `scan`. Replace the sample directory with the specific application or model directory you want indexed. Repeat only for other approved directories.

Set `filegnos_python` to the returned path.

```sh
filegnos_python='/absolute/path/from/the/python/field'
"$filegnos_python" -B -m filegnos scan "$HOME/Models" --enrich 0 &&
    "$filegnos_python" -B smoa.py inventory --json
```

`--enrich 0` limits this scan to filesystem metadata. A running service may already have its own background policy. Running `-m filegnos enrich --limit 100` with the same Python interpreter can read pending files across the **entire database**, including other directories. Confirm that scope separately before enabling enrichment. For ongoing updates, Filegnos can poll specific directories using `serve --watch DIR`. Keep the index and full reports private because they can contain local paths and model names.

### Configure and serve models on Apple Silicon

Use a native arm64 terminal. The assistant backs up your existing configuration and report before inspecting them, using `.bck`, `.1.bck`, `.2.bck` and so on. Publication preserves another numbered backup of the files it replaces.

The assistant proposes profiles from installed engines, model weights and local OpenCode routes. It proceeds with verified matches and reuses checks for the same project. One profile is enough. Unused examples in a draft require no decision. The assistant groups unresolved pairings and requests for permission, such as a targeted Filegnos scan or a read-only DMG mount, in one message. Shell history stays off unless you separately authorize it for a specific need. The [setup utilities guide](tools/SETUP.md) describes validation and publication.

The default target is `~/.config/smoa/mac.json`, with `mac.discovery.json` beside it. After publication the assistant returns **one command** to run in your terminal, using the prepared Python interpreter, the absolute path to `smoa.py` and `serve --config /absolute/path/mac.json`. Validation with `--defer-auth` still checks paths, model selections, routes and credential references.

`serve` runs the configured server **in the current terminal**, prints its PID and waits. **Ctrl+C** stops SMoA and its owned server process group. It selects a sole matching profile automatically; multiple candidates require a choice. Credentials are requested through hidden terminal input only when needed. Personal keys stay in Keychain; any changed authentication references are saved with a numbered configuration backup. An already active service is verified without launching a duplicate or taking ownership of its process.

From a checkout with the prepared interpreter:

```zsh
python3 -B smoa.py serve --config "$HOME/.config/smoa/mac.json"
python3 -B smoa.py serve omlx
python3 -B smoa.py serve ds
python3 -B smoa.py serve unsloth
python3 -B smoa.py serve splash
```

With the installed CLI, use `smoa serve omlx` (or another service/profile name). `ds` aliases `dwarfstar`. `splash` selects only an oMLX profile whose existing model settings explicitly enable Splash for that model; SMoA does not invent a standalone Splash configuration. oMLX owns the external Splash process as described in its [integration guide](https://github.com/jundot/omlx/blob/main/docs/Splash.md). Prefer the assistant's absolute command when the prepared interpreter or CLI is outside PATH.

Serving is separate from the IPM coding workflow. For that workflow, `benchmark CONFIG` calibrates and confirms roles, then `run` uses the resulting path printed as **Confirmed configuration**. A setup with `sequence={}` can be served but cannot yet run IPM tasks. `launcher-check CONFIG --html CONFIG.card.html` remains available for an optional static technical card. Rerunning the launcher repeats the Filegnos check, shows the current inventory and generates a new prompt. This also works for repairing an earlier discovery with `CHANGE_...` placeholders.

**Keep the assistant's inference service running while completing the setup prompt.** Stop it and any other inference servers before calibration. The hosting model can differ from SMoA's selected models. Leave Filegnos running.

Existing files stay in place until the assistant backs them up and publishes a validated replacement. This also handles old awaiting-agent scaffolds. Declining the initial question preserves the configuration and exits. If you choose to authorize history inside the assistant, first save pending zsh history with `fc -AI` in the original terminal; discovery cannot read unsaved history from its parent shell.

### Direct installation and discovery

On Apple Silicon, the direct CLI can install the `smoa` command for your account and prepare a profile. Start from the checkout with Python 3.11+, Git and a [running Filegnos service](#required-filegnos-service). On Linux and macOS, use `inventory` to inspect indexed applications and models without installing the CLI.

```bash
python3 -B smoa.py install
```

The following menu applies to interactive `install` and `discover` when a configuration is needed. The prompt launchers above skip this menu.

**How should SMoA discover local services and models?**

| Key | Action |
| --- | --- |
| **1** or **Enter** | Create a legacy awaiting-agent scaffold and print the setup prompt. |
| **2** | Discover local executables, settings and weights, with permission to also read zsh and bash history for this operation only. |
| **3** | Automatically discover installed executables, OpenCode settings, and model weights on disk without history. |
| **0** | Cancel before discovery and installation. |

The second option helps if you start a service with custom paths or ports. SMoA extracts only hints relevant to configuration. The report may include local paths, model IDs, and port numbers. It does not save original history lines or API key values. Any derived information stays in the two local files. Permission to read history is not retained for future runs.

If multiple weight variants or OpenCode routes match a profile, interactive discovery offers a numbered selection with the paths, sizes and route IDs. Enter or `0` leaves that profile incomplete. A pair with different model identifiers needs explicit confirmation. Inventory-only and noninteractive discovery never guess between ambiguous candidates; use `--select` and `--route` to bind them explicitly.

Discovery is static. It works even when all engines are stopped. It does not query ports, start services, or load weights. Testing service processes is a separate command.

If no Git project is found in the starting directory, the program asks for the project directory. You can press Enter to provide it later and generate a draft configuration. You can also specify it at the outset with `python3 smoa.py install --repo "$HOME/Developer/my-project"`.

### Installed files

| Destination | Contents |
| --- | --- |
| `~/.local/bin/smoa` | Command that uses the Python interpreter with which you installed SMoA |
| `~/.local/share/smoa/0.4/` | Application code, documentation, and license |
| `~/.local/share/smoa/0.4/.smoa-install.json` | Installation manifest with a `build_id` and SHA-256 hashes for the program files and command |
| `~/.local/share/smoa/backups/` | Private backups created by updates and manual archives of CLI files or launcher caches |
| `~/.config/smoa/mac.json` | Configuration used by probe and run |
| `~/.config/smoa/mac.discovery.json` | Inventory results and any missing entries |

Installation applies only to your user account and leaves shell configuration files unchanged. If a profile already exists, it is preserved and discovery is not repeated. Another executable named `smoa` at the destination blocks installation and is not replaced. Installation does not start inference. The first interactive `run` offers a separate calibration after confirmation; see [calibration and inventory](docs/CALIBRATION.md).

After calibration, SMoA prints a GitHub contribution prompt containing the complete
portable JSON report. It can be copied or photographed for use on another system.
Reviewed reports in `calibrations/` can supply matching shared references on future
runs; no upload or download happens automatically. See [sharing and reuse](docs/CALIBRATION.md#sharing-a-result-through-github).

With a complete configuration, you can use the installed command from another directory. If `~/.local/bin` is in PATH, you can call `smoa` directly.

```bash
~/.local/bin/smoa probe
~/.local/bin/smoa run --prompt-file request.md
```

To repeat discovery without changing the existing profile, run `~/.local/bin/smoa discover --repo "$HOME/Developer/my-project" --out mac-2.json`. Then use `~/.local/bin/smoa probe mac-2.json` and `~/.local/bin/smoa run mac-2.json --prompt-file request.md`. Each new interactive discovery asks you to choose its sources again. Ordinary runs of the two cycles do not ask this question.

### Update, uninstall or restore the CLI

**For a routine update**, run `python3 -B smoa.py install` from the current checkout. The installer uses the manifest to distinguish builds that share the same `0.4` version. It reuses a matching installation. When the installed files match their manifest and the build has changed, it saves the previous CLI before installing the new one. Your existing profile stays in place.

**If setup reports a conflict**, the interactive Apple Silicon launcher lets you press **Enter** to stop before preparing Filegnos or **y** to continue from the checkout with the installed CLI unchanged. Inventory-only launchers and `setup-prompt` give an informational notice and continue.

An older installation without a manifest or a damaged installation may require a manual uninstall. If the command belongs to another program or ownership is uncertain, inspect the reported paths before trying again. The assistant never moves installed files.

**Start with `sh ./uninstall.sh --dry-run`** from a current SMoA checkout on Linux or macOS. With a standalone launcher, use the checkout in `~/.cache/smoa/launcher-source-v16/` or the absolute script path printed by the launcher. The script uses Python 3.11+ locally without downloads or a running Filegnos service.

Even when the CLI is absent, the script lists the command at `~/.local/bin/smoa`, version directories such as `~/.local/share/smoa/0.4/`, launcher caches named `launcher-source` or `launcher-source-vN` under `~/.cache/smoa/`, configuration and backups. It acts on **one group per run**. Add `--dry-run` to any command below to preview the exact paths without changing files.

| Action | Command |
| --- | --- |
| Archive the active command and its program, or the remaining recognized component if one is missing | `sh ./uninstall.sh` |
| Archive version `0.3` and include the command only if it points to that version | `sh ./uninstall.sh --version 0.3` |
| Archive only the named launcher cache | `sh ./uninstall.sh --cache launcher-source-v12` |
| Restore the latest backup | `sh ./uninstall.sh --restore` |
| Restore a specific group from its backup | `sh ./uninstall.sh --restore "/absolute/path/to/backup"` |

For example, the default action can archive a recognized `0.4/` directory left behind after the command disappeared. Run `--cache` from a separate checkout and outside the selected cache. Only an inactive, recognizable SMoA Git checkout with a clean working tree can be archived.

Uninstall and restore require confirmation in an interactive terminal. Archiving the active command makes `smoa` unavailable until you restore or reinstall it. The archive leaves all other versions, caches and backups in place. Your profiles, reports, calibration results, credentials, models and Filegnos data are preserved. [Filegnos recovery](docs/FILEGNOS.md#recover-an-incompatible-installation) is a separate operation.

**Keep the printed backup path.** Restore checks the integrity of the saved group and moves its files back only to vacant paths. To undo an update, first archive the new CLI, then pass the backup path printed by the **update** to `--restore`. Without a path, the latest backup would restore the new CLI you just archived.

To install a fresh copy, run `python3 -B smoa.py install` from the checkout. Alternatively, rerun guided setup on Apple Silicon. When the CLI is absent and setup detects a verified backup from a manual CLI uninstall, the assistant asks for separate approval after publishing a validated profile, even in a new session. It then uses `install --from-setup CONFIG --confirm-reinstall` to install the current build in vacant paths. If you decline, you can still use the absolute Python command. Inventory-only setup never reinstalls the CLI.

### Non-interactive use

For troubleshooting, share the number after **SMoA diagnostic code**. It combines
the detected issue categories without paths or credentials. Decode it with
`python3 smoa.py decode NUMBER`, or inspect an existing file with
`python3 smoa.py diagnose /path/to/mac.json`. See the [stable diagnostic code
legend](docs/DIAGNOSTICS.md). A new discovery provides more detail than an old
placeholder file; code `0` is not a successful inference or Metal test.

Legacy diagnostic commands can also print a code-specific support prompt that collects facts in a structured JSON reply. For an earlier error, use `python3 smoa.py decode NUMBER --prompt`; on macOS, append `| pbcopy` to copy it. This optional [support workflow](docs/DIAGNOSTICS.md#copyable-support-prompt) does not update configuration. The setup script generates an actionable setup or repair prompt and does not print that support block.

Use `python3 -B smoa.py setup-prompt` to print the platform-specific instructions even before Filegnos is installed. This command leaves preparation to the assistant. Optional `--repo`, `--launcher` and `--out` arguments set the project, originating script and configuration path. Add `--show-inventory` to display results from an already running Filegnos service first. To explicitly authorize the same preparation as a launcher from the command line, run `python3 -B smoa.py prepare-setup`. Both commands ask before copying. Noninteractive input leaves the clipboard unchanged.

On Apple Silicon, `python3 -B smoa.py launcher-check /path/to/mac.json` performs static verification and shows the technical card. Pass `--quiet` to suppress the display.

The system card uses one snapshot for the terminal, JSON and HTML. Selected weight metadata comes from the current validation when available; other inventory entries are explicitly marked as recorded in the discovery report. Missing or partial metadata is distinct from missing weights. Sizes are weight files on disk, not runtime memory requirements, and context values are configured limits. Project checks are shown without executing them. Display/export does not start inference or repeat the broad discovery.

```bash
python3 smoa.py launcher-check /path/to/mac.json --details --inventory
python3 smoa.py launcher-check /path/to/mac.json --html /path/to/mac.json.card.html
python3 smoa.py launcher-check /path/to/mac.json --json
```

`--details` includes full paths and routes in the terminal; `--inventory` includes unselected entries. `--json` emits the same structured snapshot used by both views. The HTML is a single local file with embedded styles and small interactions, no external assets or network requests. Credential fields are excluded and recognized credential arguments in checks are redacted; the snapshot can contain local paths and model names. Exports use private permissions and refresh only a previous generated SMoA card; unrelated files, symlinks and configuration/report paths are preserved. Exit status is `0` for a valid setup, `1` for an incomplete setup (whose card can still be exported), or `2` if export fails. `--quiet` cannot be combined with display/export options.

Without a terminal, history is excluded by default. The program ignores any answers piped into the menu. The `install` and `discover` commands support these alternative options.

- `--no-history` skips the question and uses automatic discovery only.
- `--assistant-setup` prints the assistant prompt and creates a legacy private scaffold only on Apple Silicon. Use `setup-prompt` to skip the draft. The flag cannot be combined with history flags or `--inventory-only`.
- `--with-history` explicitly authorizes the standard history files for a single run.
- `--history PATH` authorizes only the specified file. This option can be repeated.

For assistant-driven candidate generation, `discover --json --summary` writes the full candidate and report but emits compact JSON, without support blocks or interactive selection menus. The prompt reads the short [local setup tools](tools/SETUP.md) guide first and requests other documentation only for specific issues. Specify `--no-history` or an explicitly authorized history option, plus verified model, route, executable and check arguments. Omitted inventory entries are counted explicitly; inspect needed fields in the saved full report when necessary.

During the first inventory, the assistant checks executable candidates, search limits and omitted entries before describing an engine as missing. An engine flag such as `dwarfstar_missing` can mean that no executable was selected yet, even when a candidate was found. The assistant checks the paths first and uses a unique verified server directly. If several plausible executables remain, it asks which one to use. It reports the scope of any incomplete search.

To remove this version, delete the command and code directory listed in the table. Profiles in the configuration directory are independent and can be kept.

## Generating mac.json without installing

For an Apple Silicon profile, start in the extracted `smoa` directory with Filegnos running and specify your local project. Keep configuration files outside the repository, as they may contain account paths and model names.

```bash
python3 smoa.py discover --repo "$HOME/Developer/my-project"
```

Replace the path with your actual project path. If you use a virtual environment or version manager, run the command in the terminal where your executables are normally available. Use `--inventory-only` to display the report in the terminal without creating files.

Command discovery is independent of OpenCode configuration and previous use. The full report includes a bounded PATH inventory with command paths, precedence and broken-link evidence; unfamiliar commands such as `splash` are detected without assuming their role or compatibility. Use `--command NAME` to request an exact lookup even after inventory limits. The generated prompt captures the original terminal's PATH directories and passes them through `--path-dir`, so a different PATH inside Studio does not hide those installations. Shell aliases and functions remain specific to their originating shell; the [setup guide](tools/SETUP.md#commands-in-path-and-mounted-applications) explains how to identify them without executing them.

Discovery runs locally and starts neither OpenCode nor inference engines. It does not execute shell history lines. It reconstructs commands from allowed arguments, binding services to 127.0.0.1. It queries Filegnos through its local Python client and sends no prompts.

| Source | Available information | Limitation |
| --- | --- | --- |
| zsh and bash history saved on disk, with consent only | Recognized launch commands, ports, weight directories, local paths, and DwarfStar context settings | A command may be outdated or may never have worked. |
| Filegnos and engine settings | Indexed executables and their roles, GGUF files, safetensors directories, shard maps and missing parts | Structural checks do not prove compatibility or that a model will fit in available memory. |
| Local OpenCode JSON or JSONC | Provider, port, alias, and server ID | A configured provider does not imply that its model is loaded. |
| PATH, standard directories, explicit paths, and authorized history | Executables to include in launch commands, including an existing uv project `.venv` | Multiple history candidates require `--bin`; discovery never runs uv or installs an environment. |
| Repository | Git root and a suggested pytest command, when applicable | If the project uses other tests, specify `--check`. |

### The two generated files

Profile discovery on Apple Silicon produces two files. The portable `inventory` command only prints its results.

- **mac.json** sets `cycles` to 2. The [bundled example](docs/MODELS.md#example-models-and-execution-environments) reuses four profiles across the default six sessions. The names illustrate model/role logic and can all be replaced. The `commit_paths` field remains empty.
- **mac.discovery.json** contains the complete inventory, including unassigned variants, weight paths, formats, byte counts, structural checks, architecture and quantization metadata when readable, nominal catalog matches, OpenCode matches, required environment variables, and issues for each profile. The `matches_by_service` and `routes_seen_in_history` fields help distinguish declared configurations from observed commands. `backend_verified: false` records that static discovery has not proved Metal use.

Both files are created with private permissions. Direct `discover` refuses to overwrite them; use an option such as `--out mac-2.json` for another candidate. The assistant setup workflow uses `backup-setup` and `publish-setup --replace-existing` to replace the target after validation while preserving numbered backups. The configuration is a **draft** if any entries need clarification. The report's `configured` field indicates whether candidate bindings and project settings are complete. `roles_assigned` separately indicates a nonempty sequence; execution validates every active phase. Required but missing variables appear in `env_missing`. Actual model loading is tested separately.

### Resolving ambiguities

Use only the options you need. This example includes an external drive, a manually compiled executable, and a specific model variant.

```bash
python3 smoa.py discover --repo "$HOME/Developer/my-project" \
  --models "/Volumes/Models/LLM" \
  --bin "dwarfstar=$HOME/Developer/ds4/ds4-server" \
  --select "D_Q4=/Volumes/Models/LLM/Qwen4-35B-A3B-Q4_K-Routed-BF16.gguf" \
  --route "D_Q4=dwarfstar/Qwen4-35B-A3B" \
  --check "python3 -m pytest -q" \
  --out mac-2.json
```

- `--select` chooses a safetensors model directory or a GGUF file; for a split GGUF, choose the first part. `--route` chooses an existing local OpenCode entry. If the model names on disk and in the provider differ, use both options. Repeat them to change other profiles.
- `--config candidates.json` replaces the example profiles with your own, including models absent from the catalog. A template containing only `{"profiles":{"local_model":{"engine":"dwarfstar"}}}` defers role assignment until after benchmarking. Bind its weights with `--select local_model=…` and its existing provider route with `--route local_model=…`. See the [complete workflow](docs/CALIBRATION.md#models-outside-the-catalog) and [role selection guide](docs/ROLE_GUIDE.md).
- Automatic `discover` searches the existing index, including nonstandard directories, and checks known model locations and settings. Passing `--models` or `--select` switches model discovery to a focused search. `--models` adds an indexed directory to known model locations. Missing, stale, excluded or incomplete coverage of a requested directory can stop a focused lookup. Gaps in other default locations are reported as warnings. `--engine-dir` narrows application searches independently. Incomplete models and inventory-only entries cannot be assigned.
- `--bin` accepts the names `unsloth`, `omlx`, `dwarfstar`, and `opencode`, and explicit overrides take precedence. OpenCode prefers the dedicated `~/.opencode/bin/opencode` install before PATH wrappers. Other engines keep PATH precedence. Commands run directly without a shell: shell aliases and a historical custom `opencode -m ...` do not override the selected provider/model.
- oMLX discovery checks known app locations and PATH wrappers, retaining unavailable entries in `installations.omlx`. It distinguishes the command file from its target: a wrapper forwarding to an absent `/Volumes/.../omlx-cli` reports `missing_mount_target`, its target and the required mountpoint, while a working alternative remains selectable. It inspects literal shims without executing them, preserves the app's custom base path, and rejects GUI executables or DMGs as server commands. A mounted CLI requires that volume on later runs. The assistant can help mount a verified existing image with authorization, without launching its app; the discovery utilities never mount or install anything. A persistent installation is another option; see the [official macOS installation](https://github.com/jundot/omlx#macos-app).
- A single eligible Filegnos candidate can fill a missing executable after explicit paths, standard locations and any authorized history have been checked. Use `--bin` for an ambiguous choice. DwarfStar recognizes `ds4`, `ds4-server`, service-like `ds4-*` variants, and plain `exec ./ds4 ...`. The guided prompt passes `--no-home-search` to skip recursive home searches. In a manual discovery without that flag, if there is no eligible indexed server and the command is still unresolved, SMoA searches executable `ds4*` files under the home directory, up to 6 directory levels and 50,000 entries. Hidden, cache, Library and system directories are excluded; candidate files are never executed. SMoA needs the HTTP server `ds4-server`: the interactive `ds4` CLI and helper tools only help locate its checkout. A unique `ds4-server` can be selected automatically after a complete scan; multiple servers, `ds4-server-*` variants or a partial scan require a numbered choice. Other custom server names require `--bin`; the report records the inventory and whether the search was truncated.
- For an unresolved DwarfStar installation in a known directory, pass repeatable `--engine-dir PATH`, for example `--engine-dir "$HOME/AI"`. Any accessible directory can be used, including outside home. These roots replace the fallback home search while retaining explicit `--bin` and PATH precedence. An explicitly supplied directory symlink is resolved once; internal directory links are not followed. Each scan retains its depth/entry limits and reports why it was incomplete, plus matching files lacking execute permission. An incomplete search never establishes that DwarfStar is absent or that a found server is unique. This lookup searches executable metadata, independently of model sizes, without installing tools or running candidate files.
- A same-line `cd … && ./ds4 ...` supplies an explicit base. Otherwise, a recorded `./ds4 -m weights/model.gguf` can be resolved against the selected existing executable, without guessing a working directory from separate history records. Inferred paths must remain inside home and exist; the report marks `path_resolved_from_executable`. DwarfStar weight discovery also includes adjacent `models`, `gguf` and `weights` directories. This executable search is separate from the model inventory and does not scan every file under home for model weights.
- DwarfStar profiles explicitly request `--metal`. Discovery preserves `--ssd-streaming`, `--mtp`, `--mtp-timing` and a literal `--ssd-streaming-cache-experts` count or `NGB` budget from one recent launch of the same weights and executable. Shell variables such as `$MODELLO`, `$CTX` and `$ESPERTI` are not evaluated. Unresolved or unmatched SSD/MTP settings are reported for manual review of the generated profile's `start` command; they are not applied to other models.
- Common `uv run`, `uv tool run`, and `uvx` launch forms are recognized without running uv. A `uv run --project /path ...` or `cd /path && uv run ...` command can locate an already installed `/path/.venv/bin/ENGINE`. Discovery does not recreate ephemeral uv tool environments or interpret arbitrary wrapper options.
- `--history` replaces the default history sources, including macOS session histories, with one or more regular files. `--no-history` skips this source. Lines from sessions that are still open may not have been written to disk. Shell aliases, complex scripts, and command substitutions are not interpreted.
- `--opencode-config` lets you specify alternative files. Static V1 and V2 formats are recognized. Direct launches use explicit HTTP endpoints on localhost or 127.0.0.1, with a port and either an empty base path or `/v1`. Remote or dynamic providers and URLs containing credentials are excluded. The current OpenCode port takes precedence over an older launch command. Discovery does not reconfigure the service.
- The program does not extract API keys from history. It can reuse `apiKey` from the matched local OpenCode provider/model, including `{env:NAME}` and `{file:PATH}` references. Configurations store only source paths and route identifiers; keys are read into memory when needed and are not written to SMoA configurations or reports. Relative credential files resolve against the defining OpenCode config directory. Missing references are reported as local credential-setup issues.
- Existing SMoA profiles with missing `OMLX_API_KEY` or `UNSLOTH_API_KEY` automatically look for a matching OpenCode credential. `key_env` and OpenCode `{env:NAME}` references resolve an explicit environment value first, then SMoA's native macOS Keychain entry. Selected credentials are passed in memory to the engine and OpenCode subprocesses; the parent shell is not changed. Do not attach history or keys to a chat.

### Optional credential setup on macOS

The launchers skip credential setup. By default, `serve` asks for authentication in the terminal only when needed. To configure both Unsloth Studio and oMLX separately in advance, run `python3 -B smoa.py credentials --all-supported` on macOS. This optional command offers each engine's menu even if it is stopped or missing and reuses saved choices when possible.

Choose **1** to record a public default in `CONFIG.credentials.json` without storing a secret. The personal-key options use hidden terminal input or an existing credential source and save the value in the native macOS Keychain (`org.smoa.api-keys`). The choice determines what gets saved. SMoA never puts personal keys in setup prompts, command arguments, configuration JSON or shell startup files.

| Service | Public client value | When it applies |
| --- | --- | --- |
| Unsloth Studio | `not-needed` | This is a client placeholder, not a default password. Keyless API Access is **off by default** and must be enabled with **full** scope on loopback. Otherwise create a full-access key in Studio Settings → API; an inference-only key cannot load models. [Policy](https://github.com/unslothai/unsloth/blob/main/studio/backend/utils/keyless_api_access.py) |
| oMLX | No server key; client placeholder `omlx` | The server defaults to no key on loopback. Its official OpenCode integration omits `apiKey` when none is configured; `omlx` is a fallback for clients requiring a string. A configured personal key must still match. [Server settings](https://github.com/jundot/omlx/blob/main/omlx/settings.py), [OpenCode integration](https://github.com/jundot/omlx/blob/main/omlx/integrations/opencode.py), [client fallback](https://github.com/jundot/omlx/blob/main/omlx/integrations/base.py) |
| DwarfStar | `dsv4-local` | Client placeholder; `ds4-server` requires no server key. [Client documentation](https://github.com/antirez/ds4/blob/main/docs/CLIENTS.md) |
| DFlash | None of its own | Uses the authentication of its hosting engine. |
| Splash | No key by default when standalone on loopback | Its standalone server supports optional `--api-key`/`SPLASH_API_KEY`. When managed by oMLX, oMLX supplies a random internal key automatically; no additional user credential is needed. SMoA currently has no direct Splash runtime, so this menu configures oMLX rather than a separate Splash key. [Splash server](https://github.com/incoai/splash/blob/main/docs/server.md#network-and-authentication), [oMLX integration](https://github.com/jundot/omlx/blob/main/docs/Splash.md#how-it-works) |

In the optional credential menus, choosing **1 for both services** saves both public-default preferences even when neither service is installed or running. Bounded, read-only GET checks add verification when reachable; they never start/stop a server, load a model or run inference. A health endpoint alone does not establish authentication. A successful result is `verified`. Offline services, rejected credentials and unsupported responses leave the preference `unverified`; a failed probe displays its reason and lets the menu continue. It does not prove that the selected authentication works. Being able to chat inside Studio does not by itself prove external API or model-management access. Public choices go in `CONFIG.credentials.json`. A saved default remains the engine's preference if discovery later finds a different port, while verification for that new endpoint starts fresh. Generated profiles bind `auth_default` to the selected engine/port/route; public client strings are never supplied as server passwords. The assistant reuses these preferences and combines active-service, authorized launch-history and model-file evidence. Any remaining authentication questions belong to `serve` in the user's terminal, after publication.

Unsloth's [direct llama-server guide](https://unsloth.ai/docs/basics/inference-and-deployment/llama-server-and-openai-endpoint) uses `sk-no-key-required` for that separate server. Its [Studio SDK guide](https://unsloth.ai/docs/integrations/connect-python-sdk-to-unsloth) instead uses a generated `sk-unsloth-...` key. SMoA's Unsloth profile manages Studio, including its model-management API; those authentication modes are not interchangeable. Choosing a personal key in the optional credential menu clears that engine's saved public-default preferences; the assistant carries the new reference into the published configuration. If `serve` needs to repair authentication later, it saves only the corrected references in `mac.json` after successful access, preserving a private numbered backup. Personal key values stay in the native Keychain or existing credential source.

To configure or rotate a personal key manually:

```sh
smoa credentials --set UNSLOTH_API_KEY
smoa credentials --set OMLX_API_KEY
```

Only the name is a command argument; the value is requested in the terminal. Configure an OpenCode provider with `"apiKey": "{env:OMLX_API_KEY}"` (or its actual variable name) to use the Keychain-backed value through SMoA. Standalone OpenCode does not itself resolve SMoA Keychain entries. Existing literal/file/provider credentials remain compatible, and terminal setup can copy one into Keychain, but it does not erase the original, edit OpenCode or remove old backups. In particular, existing oMLX settings and older scripts may still contain plaintext; copying a key is not a migration of those files.

For the assistant's read-only check of an already active service, use `smoa credential-probe --engine unsloth --port 8888 --default`, or replace `--default` with `--key-env UNSLOTH_API_KEY`. Output contains only endpoint/status data, never the key or response body. The documented behavior can differ across installed versions; a live check establishes access for the current endpoint, not future inference quality.

If a model has several quantizations, the program first looks for an exact match with the server ID. If two variants remain equally suitable, it stops at the list of candidates. A single model-family match is marked `family` in the report. The program does not infer model quality from usage frequency.

Once the role mapping is complete, test one service at a time with `python3 smoa.py probe mac.json`, then use `python3 smoa.py run mac.json --prompt-file request.md`. The probe loads weights and stops services. Unlike discovery, it requires the actual engines to be installed and runtime evidence of Metal use. For candidates with no mapping or a partial mapping, begin with `python3 smoa.py benchmark mac.json`: after confirmation it measures the role cases and coding task, then offers assignments for the user to confirm or change. Only the confirmed `selected-config.json` is ready to supply the chosen mapping to `run`.

## Quick demo

Run the demo from the extracted `smoa` directory on macOS or Linux, with Python 3.11 or later and Git. No additional packages are required.

```bash
python3 smoa.py demo --out ipm-demo
```

The demo uses a fixed example and simulated local HTTP services. The processes, shutdown and startup sequence, files, checks, and commit in the clone are real. In the example, two exporters drop zero values. After the first change, five of six checks pass. The second investigation finds the remaining CSV case, and the second change brings the total to six of six. The [example directory](docs/example/) contains the reports from a completed demo run.

This fixture deliberately needs two cycles: `demo --cycles 1` ends blocked on its remaining failed check. Extra demo cycles validate the corrected code without further edits.

To run the suite in `test/` from the repository root, use `python3 -B -m unittest discover -v`. To run one module, use its package name, for example `python3 -B -m unittest -v test.test_launcher`.

The **Portable Filegnos inventory** workflow runs only when started manually from GitHub Actions. Pushes and pull requests do not start it.

To use your own models, configure the machine once. For each task, run the following command from the program directory.

```bash
python3 smoa.py run mac.json --prompt-file request.md
```

Alternatively, write the prompt in the shell with `--prompt "Fix the loss of zero-duration events"`, or pass a multiline prompt through standard input with `--prompt-file -`. In a terminal, with no prompt options and no `brief` field in the configuration, the program asks for the initial request once. Explicit prompts take precedence over the legacy `brief` field. Each run prints its output directory. Use `--out` to choose a new directory outside the project.

### Choosing the number of cycles

```bash
smoa run --cycles 1 --prompt-file request.md
smoa run --cycles 2 --prompt-file request.md
smoa run --cycles 3 --prompt-file request.md
```

`--cycles N` overrides the configuration's `cycles` integer; the default is 2. Without `--cycles`, interactive `run` offers `1`, `2`, or `type` to enter another positive integer; Enter uses the configured count, or 2 if absent. Non-interactive runs and prompts supplied through standard input use the configured count without opening the menu. Assignments for later cycles remain available when a run selects fewer cycles. `demo` and `probe` also accept `--cycles`.

One cycle performs I1, P1 and M1, then requires its checks to pass. Two cycles add the independent review I2, P2 and M2. Additional cycles repeat the review against the preceding Maker's cumulative diff, untracked-file list and checks. Each Investigator receives the original request but no previous plan as an initial attachment. Every configured cycle runs, even if earlier checks pass. The last Maker's checks must pass before completion or an authorized local commit.

Existing six-phase `sequence` configurations remain valid. Later cycles inherit I2/P2/M2 profiles and their fallbacks, with explicit phase overrides allowed. For one cycle, only I1/P1/M1 assignments are required. `--review-second` still refers specifically to I2 and requires at least two cycles.

## Unattended runs

After setup, submit one request from a terminal or a task runner. Pick a fresh output directory outside the target repository for each task.

```bash
smoa run --prompt-file request.md --out "$HOME/smoa-runs/fix-export-001"
```

The command runs in the foreground. Leave it running until it exits. A scheduler can read `status.json` in the output directory to follow the current phase, profile, attempt, retries, token metrics and check results. SMoA replaces this file atomically. The full history is in `events.jsonl`.

| State | What is happening |
| --- | --- |
| `running` | SMoA is preparing the clone, starting an engine, running a session or checking its work. |
| `cooling` | The next engine launch is on hold while macOS reports elevated thermal pressure. |
| `retrying` | The previous attempt ended. SMoA records the reason and the profile for the next attempt. |
| `completed` | All configured cycles finished and the final checks passed. For N cycles, inspect `cycle-N/maker.md`, `MN.checks`, `MN.diff` and the clone in `repo/`. |
| `blocked` | A failure requires review or the retry budget ran out. The command exits unsuccessfully and leaves the clone and logs available. |

### Recovery policy

The [example configuration](mac.example.json) includes the following settings. Existing configurations inherit the numeric defaults. Switching profiles requires a `fallbacks` entry.

```json
{
  "idle_timeout": 300,
  "agent_timeout": 1800,
  "thermal_timeout": 300,
  "max_retries": 2,
  "fallbacks": {
    "P1": "U_MG15",
    "M2": "X_I2M"
  }
}
```

All timeouts are in seconds. Each phase gets one initial attempt and up to `max_retries` additional attempts (0 to 3). The supervisor shuts down the client and the managed service and checks the ports before another attempt. The last retry uses the configured fallback if present. All attempts use fresh OpenCode sessions. Earlier phases stay complete.

| Condition | Supervisor response |
| --- | --- |
| No useful OpenCode events for `idle_timeout` | Stop the attempt. Text, reasoning, steps and completed tools count as progress. Retry notices, background waits and supervisor heartbeats do not. Increase this limit if the model regularly takes longer to emit its first event. |
| Client still running at `agent_timeout` | Stop the attempt even if events keep arriving. Each attempt has its own deadline. |
| Context overflow, truncated generation or a continuing tool step using at least 90% of a known context window | Start fresh with a smaller attachment budget and instructions to inspect only the relevant code. Keep the operator's request intact. |
| Transient request error, server exit or startup timeout | Restart the service. In the example, repeated DwarfStar request failures in P1 move the last attempt to Muse Glimmer in Unsloth Studio. |
| Incomplete Markdown report | Keep the partial report and give the phase another attempt within its budget. |
| Serious or critical thermal pressure before launch | Wait up to `thermal_timeout` for a nominal or fair reading. Block the run if the machine stays hot. Critical pressure detected during a supervised load or agent session stops the attempt. |

If Qwen runs out of context during M2, the Maker keeps the current clone, including partial edits. Its next session is instructed to inspect the diff before continuing. In the example, the last attempt uses Inkling 2 Mini with oMLX. Each failed Maker attempt that reaches recovery with changes leaves a diff and an untracked-file list. Review any external side effects separately. Retrying a tool cannot undo work outside the clone.

SMoA stops on a wrong model ID, an occupied port, a failed shutdown, an unexpected change during a read-only phase, or a change to the clone's HEAD. Authentication and configuration errors require correction. A timed-out check counts as a failure. The first cycle passes failures to the second Investigation. Final check failures block the result and prevent an automatic commit.

On macOS, the supervisor uses Apple's [thermal pressure levels](https://developer.apple.com/documentation/foundation/processinfo/thermalstate-swift.enum). It samples during the agent session about every five seconds. An unavailable reading appears as `unknown`. SMoA leaves fan control and hardware limits to the operating system.

## The method's parabolic path

![Investigation, Plan, and Make across descriptive, prescriptive, analytical, and synthetic dimensions](docs/quadrants.svg)

**I-P-M means Investigation → Plan → Make.** The horizontal axis runs from descriptive to prescriptive. The vertical axis runs from analytical to synthetic. Investigation moves from breaking down questions to bringing the findings together. Plan reviews those findings and develops a design synthesis. Make turns the design into concrete actions. The upper-left area is shared by the end of Investigation and the beginning of Plan, so the four areas correspond to three phases.

| Phase | Operation | Deliverable |
| --- | --- | --- |
| Investigation · Investigator | Breaks the request into questions. Develops a thesis and antithesis, looks for supporting evidence and counterexamples, and identifies established facts and open questions. Leaves the design decision to the Planner. | `investigation.md` |
| Plan · Planner | Reviews the evidence in the repository, distinguishes constraints from assumptions, and develops a design synthesis. Critical review and the decision remain in the same Plan session. | `plan.md` |
| Make · Maker | Opens a new Build session. Breaks the decision into actions, changes the code, and records the work performed. | `maker.md`, diffs, and checks |

Investigation breaks down questions; Make breaks down actions. This distinction keeps a list of possible solutions from becoming the plan before the problem has been verified.

The thesis and antithesis are two reasoned positions in the same document. The code checks that the document contains the expected sections and that each section has text. Assessing the strength of the evidence remains the Planner's responsibility. If a required heading is missing or a section is empty, SMoA saves the partial result in a `*.incomplete.md` file and applies the [recovery policy](#recovery-policy).

### Six OpenCode sessions

The default two cycles use six OpenCode sessions; N cycles use 3N sessions before retries. OpenCode runs one session per phase in each cycle. The model profile assigned to a session can be changed in `sequence`. [MODELS.md](docs/MODELS.md) maps the diagram's areas and the default six sessions to illustrative model families and local engines.

| Phase | OpenCode agent | Added to the original prompt |
| --- | --- | --- |
| I1 | plan | Investigation instructions |
| P1 | plan | Investigation I1 |
| M1 | build | Plan P1 |
| I2 | plan | M1 diffs, new files, and test results |
| P2 | plan | Investigation I2 |
| M2 | build | Plan P2 |

**I2 is the review.** The first solution becomes a hypothesis to test. I2 can read the updated repository. It sees the changes and results directly, without inheriting the discussion that produced the first plan. If everything works, P2 can prescribe validation alone, and M2 can finish without changing a line. The second cycle still runs to completion.

By default, Investigation-to-Plan transitions are delegated to the agents. To intervene only after I2, add `--review-second` in a terminal. With the service stopped, you can write a clarification or press Enter to delegate. P2 and M2 receive the note; any later configured cycles retain it as user guidance.

### What happens when no model is loaded

The supervisor constructs `I1 → P1 → M1 → … → IN → PN → MN` from the configured number of cycles. Agents do not select the next phase and are not tasked with replacing the service that is running them.

1. The supervisor acquires a per-user lock for the entire run. Before each launch, it checks the configured ports. If a port is occupied, it stops without terminating unrelated processes.
2. It starts the service in the foreground in a dedicated process group. It loads weights through the engine's own mechanism and checks the available status information. If loading fails or the model's identity remains ambiguous, it interrupts the transition.
3. It starts a new OpenCode session with an explicit agent and model. It saves the deliverable in the cycle directory.
4. It shuts down the service's process group and waits for it to disappear. It checks the ports again before proceeding. After a timeout, it can force termination of only the process group it started.
5. With the service stopped, after each Maker, it calculates the diff and runs the test commands. Intermediate failures inform the next Investigator. Failures after the last configured Maker block the run and any automatic commit. The supervisor never adds an unrequested cycle.

With no retries, the default two cycles run six startups and six shutdowns. Every transition uses a fresh service and agent session, including consecutive assignments to the same engine or model. Startup and shutdown times can be measured from the log.

### Limiting token use

During ordinary phase startup and `probe`, the supervisor uses management APIs only and sends no warm-up prompt. The separately authorized calibration generates test responses. Each role receives the original request and the directly relevant deliverable. Each Investigator after I1 receives the preceding Maker's raw diff, untracked-file list and checks. SMoA shortens long attachments from the middle, labels excerpts and keeps complete files in the run directory.

Set `context_tokens` on a profile when you know its effective context limit. For DwarfStar, SMoA also reads `--ctx` from the launch command and uses the smaller limit. The initial prompt budget is two UTF-8 bytes per context token, or 24 KiB when the window is unknown, with an absolute 96 KiB cap. This heuristic leaves room for tools and replies. Actual tokenization varies. If the required instructions, request and any review note cannot fit, SMoA tries a configured fallback when allowed or blocks the phase.

Six sessions can produce more than six inference requests. OpenCode can call tools and perform auxiliary tasks. Before running a real project, check providers, models used for titles and summaries, subagent permissions, and warm-up options.

During an active OpenCode attempt, SMoA records a heartbeat about every 30 seconds and an `agent_metrics` event when the attempt ends. When OpenCode reports step usage, `peak_input_tokens` includes cached input and `output_tok_s` divides reported output tokens by elapsed client time, including tool calls. Missing counts appear as `null`. Compare this rate across similar tasks. The [Metal benchmarks](docs/ARCHITECTURE.md) measure generation separately.

## Local engine configuration

Use the file generated by `discover`. For manual configuration, you can also copy `mac.example.json` to `mac.json`. Resolve any `CHANGE_…` values before starting. Each profile's launch command is a list of arguments executed without a shell. Use absolute paths or programs available in PATH. The supervisor does not execute lines taken from shell history.

- `repository` is a local Git repository. Its committed state is cloned into `repo/`, and the origin remote is removed. Ignored files, uncommitted local changes, and virtual environments are not copied.
- `checks` lists deterministic commands to run in the clone. Their dependencies must be available. The pytest command is an example you can replace.
- An empty `commit_paths` leaves changes in the clone for inspection. Listing individual relative paths enables a local commit after successful checks and verification of the allowed scope. The demo enables this for `mapper.py`. The program does not push.
- `model` is the ID exposed by the service. `opencode_model` is the `provider/model` key already configured in OpenCode. Both must refer to the same weights in the same local service. `key_env` names the environment variable containing the server key. Configure OpenCode providers separately once.
- The commands use example ports 8888, 8000, and 8100. If these change, update `port`, the corresponding command argument, and the OpenCode provider URL.

| Engine | Startup and loading | Verification |
| --- | --- | --- |
| Unsloth Studio | Local CLI and a management request to `/api/inference/load`, using an absolute `studio_model_path` for weights already available | `/api/health`, a unique path from `/api/inference/status`, and the ID in the catalog. A key with management access is required. |
| oMLX | `omlx serve --headless`, with explicit loading through `/v1/models/{id}/load` when needed | `/v1/models/status` must show only the requested ID as loaded, with no other model loading. |
| DwarfStar | `ds4-server --metal -m` with an explicit GGUF in its working directory | A running process and the ID available in `/v1/models`. The file selected at startup remains the source of the weights' identity. |

Launch options, endpoint responses, and key permissions may vary by version. In particular, Studio verification requires a verifiable path. The prototype stops on versions that report only a short name. Check for services started at login, preloaded models, or other clients using the same engines. The supervisor controls its own process groups and configured endpoints. It does not directly measure the amount of memory released and cannot control independent external processes.

Weight variants and context length matter as much as the model name when assessing memory requirements. See [choosing actual local variants](docs/MODELS.md#choosing-actual-local-variants) for the example profile settings and their limits.

### Testing engines without inference

```bash
python3 smoa.py probe mac.json --out engine-check
```

`probe` goes through the configured phases (six by default) and shuts down each service without invoking OpenCode, generating text, or modifying a repository. It is optional. With `run`, loading happens at every phase regardless. A successful `probe` verifies service control and recognized Metal evidence. Use the separate calibration to exercise generation and OpenCode on synthetic data.

## Reading a run's output

`request.md` stores the initial request. `cycle-1/` through `cycle-N/` contain each cycle's three deliverables. `events.jsonl` records phases, profiles, timings, and outcomes; `status.json` also records the selected number of cycles. `M1.checks` through `MN.checks` contain individual check results. The log's `failed` field counts failed commands. Maker diffs are cumulative relative to the initial revision. New, untracked files are listed in the corresponding `.untracked` files.

Use trusted configurations and repositories. The clone separates task files but does not isolate processes from the operating system. Limit OpenCode permissions to the project, avoid remote providers, and keep secrets out of prompts, which are passed to the client as process arguments. Retry logs use names such as `P1.attempt-2.client.log`. Recovery runs inside the active supervisor. If the supervisor itself is killed or the machine loses power, inspect the saved clone and logs before starting another run.

**Prototype status.** Offline tests use synthetic home directories, histories and weights, including configurable-cycle runs and discovery-to-run integration with simulated CLIs and services. Tests also cover calibration consent, cache invalidation, metadata parsing, backend evidence and external code assertions. They do not validate real engines, model quality or actual memory release. Those still need testing on the intended Mac. Engine versions that do not expose recognized Metal runtime evidence are blocked, including oMLX versions without suitable device metadata.

## References for checking versions

- [zsh history formats](https://zsh.sourceforge.io/Doc/Release/Options.html) and the [Hugging Face cache](https://huggingface.co/docs/huggingface_hub/guides/manage-cache).
- [OpenCode CLI](https://opencode.ai/docs/cli/), [agents](https://opencode.ai/docs/agents/), [providers](https://opencode.ai/docs/providers/), and [configuration](https://opencode.ai/docs/config/).
- [Unsloth Studio and CLI](https://github.com/unslothai/unsloth/blob/main/README.md) and [CLI inference management](https://github.com/unslothai/unsloth/blob/main/unsloth_cli/_inference.py).
- [oMLX CLI](https://github.com/jundot/omlx/blob/main/README.md), [management API](https://github.com/jundot/omlx/blob/main/docs/admin-api.md), and [model status](https://github.com/jundot/omlx/blob/main/omlx/server.py).
- [DwarfStar server](https://github.com/antirez/ds4/blob/main/docs/SERVER.md) and [supported models](https://github.com/antirez/ds4/blob/main/docs/MODELS.md).
