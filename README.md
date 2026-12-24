# SMoA 0.4 · Serial Mixture of Agents

Released under the [MIT license](LICENSE).

One prompt, two complete cycles of Investigation, Plan, and Make, with one managed model active at a time. OpenCode is the only agent client. Python controls service shutdown, startup, and model loading, and runs the workflow even when no model is available.

See the [model and environment guide](docs/MODELS.md) for example assignments and the [inference architecture guide](docs/ARCHITECTURE.md) for energy and power measurements across engines and weight formats on Apple Silicon.

## Guided installation

On macOS or Linux, open a terminal in the extracted `smoa` directory. Python 3.11 or later and Git are required. To get started, run:

```bash
python3 smoa.py install
```

The first question asks which sources to use for discovery.

**How should SMoA discover local services and models?**

| Key | Action |
| --- | --- |
| **1** or **Enter** | Automatically discover installed executables, OpenCode settings, and model weights on disk. Shell history is excluded. |
| **2** | Run the same discovery, with permission to also read zsh and bash history files on disk for this operation only. |
| **0** | Cancel before discovery and installation. |

The second option helps if you start a service with custom paths or ports. SMoA extracts only hints relevant to configuration. The report may include local paths, model IDs, and port numbers. It does not save original history lines or API key values. Any derived information stays in the two local files. Permission to read history is not retained for future runs.

Discovery is static. It works even when all engines are stopped. It does not query ports, start services, or load weights. Testing service processes is a separate command.

If no Git project is found in the starting directory, the program asks for the project directory. You can press Enter to provide it later and generate a draft configuration. You can also specify it at the outset with `python3 smoa.py install --repo "$HOME/Developer/my-project"`.

### Installed files

| Destination | Contents |
| --- | --- |
| `~/.local/bin/smoa` | Command that uses the Python interpreter with which you installed SMoA |
| `~/.local/share/smoa/0.4/` | Application code, documentation, and license |
| `~/.config/smoa/mac.json` | Configuration used by probe and run |
| `~/.config/smoa/mac.discovery.json` | Inventory results and any missing entries |

Installation applies only to your user account and leaves shell configuration files unchanged. If a profile already exists, it is preserved and discovery is not repeated. Another executable named `smoa` at the destination blocks installation and is not replaced.

With a complete configuration, you can use the installed command from another directory. If `~/.local/bin` is in PATH, you can call `smoa` directly.

```bash
~/.local/bin/smoa probe
~/.local/bin/smoa run --prompt-file request.md
```

To repeat discovery without changing the existing profile, run `~/.local/bin/smoa discover --repo "$HOME/Developer/my-project" --out mac-2.json`. Then use `~/.local/bin/smoa probe mac-2.json` and `~/.local/bin/smoa run mac-2.json --prompt-file request.md`. Each new interactive discovery asks you to choose its sources again. Ordinary runs of the two cycles do not ask this question.

### Non-interactive use

Without a terminal, history is excluded by default. The program ignores any answers piped into the menu. The `install` and `discover` commands support three alternative options.

- `--no-history` skips the question and uses automatic discovery only.
- `--with-history` explicitly authorizes the standard history files for a single run.
- `--history PATH` authorizes only the specified file. This option can be repeated.

To remove this version, delete the command and code directory listed in the table. Profiles in the configuration directory are independent and can be kept.

## Generating mac.json without installing

From the extracted `smoa` directory, specify the local project you want to work on. Keep configuration files outside the repository, as they may contain account paths and model names.

```bash
python3 smoa.py discover --repo "$HOME/Developer/my-project"
```

Replace the path with your actual project path. If you use a virtual environment or version manager, run the command in the terminal where your executables are normally available. Use `--inventory-only` to display the report in the terminal without creating files.

Discovery runs locally and starts neither OpenCode nor inference engines. It does not execute shell history lines. It reconstructs commands from allowed arguments, binding services to 127.0.0.1. It uses the Python standard library and sends no prompts.

| Source | Available information | Limitation |
| --- | --- | --- |
| zsh and bash history saved on disk, with consent only | Recognized launch commands, ports, weight directories, local paths, and DwarfStar context settings | A command may be outdated or may never have worked. |
| Engine files and settings | GGUF locations and sizes, safetensors directories, indexes, and missing parts | Structural checks do not prove compatibility or that a model will fit in available memory. |
| Local OpenCode JSON or JSONC | Provider, port, alias, and server ID | A configured provider does not imply that its model is loaded. |
| PATH, standard directories, and explicit paths | Executables to include in launch commands | A path found only in history remains a hint. |
| Repository | Git root and a suggested pytest command, when applicable | If the project uses other tests, specify `--check`. |

### The two generated files

- **mac.json** follows the two-cycle IPM schema. The [bundled example](docs/MODELS.md#example-models-and-execution-environments) reuses five profiles across six sessions. The `commit_paths` field remains empty.
- **mac.discovery.json** contains the complete inventory, including unassigned variants, weight paths, formats, byte counts, structural checks, OpenCode matches, required environment variables, and issues for each profile. The `matches_by_service` and `routes_seen_in_history` fields help distinguish declared configurations from observed commands.

Both files are created with private permissions. The program refuses to overwrite them. For another run, use an option such as `--out mac-2.json`. The configuration is a **draft** if any entries need clarification. The report's `configured` field indicates whether model mappings and project settings are complete. Required but missing variables appear in `env_missing`. Actual model loading is tested separately.

### Resolving ambiguities

Use only the options you need. This example includes an external drive, a manually compiled executable, and a specific model variant.

```bash
python3 smoa.py discover --repo "$HOME/Developer/my-project" \
  --models "/Volumes/Models/LLM" \
  --bin "dwarfstar=$HOME/Developer/ds4/ds4-server" \
  --select "X_G4=/Volumes/Models/LLM/Gemma-4-4bit" \
  --route "X_G4=omlx/Gemma-4-4bit" \
  --check "python3 -m pytest -q" \
  --out mac-2.json
```

- `--select` chooses a safetensors model directory or a GGUF file; for a split GGUF, choose the first part. `--route` chooses an existing local OpenCode entry. If the model names on disk and in the provider differ, use both options. Repeat them to change other profiles.
- `--models` adds a specific directory to search. Avoid your entire home directory or the root of a volume. Automatic discovery includes oMLX, Hugging Face, Unsloth Studio, and LM Studio directories, `~/Models`, directories inferred from launch commands, and DwarfStar weights when identifiable. Incomplete models are excluded from assignment. Uncertain entries remain visible in the report.
- `--bin` accepts the names `unsloth`, `omlx`, `dwarfstar`, and `opencode`. If an executable appears only as an absolute path in history, check `binary_hints`. Relative paths require an explicit base, such as a `cd … && ./ds4-server …` command on the same line.
- `--history` replaces the default history sources, including macOS session histories, with one or more regular files. `--no-history` skips this source. Lines from sessions that are still open may not have been written to disk. Shell aliases, complex scripts, and command substitutions are not interpreted.
- `--opencode-config` lets you specify alternative files. Static V1 and V2 formats are recognized. Direct launches use explicit HTTP endpoints on localhost or 127.0.0.1, with a port and either an empty base path or `/v1`. Remote or dynamic providers and URLs containing credentials are excluded. The current OpenCode port takes precedence over an older launch command. Discovery does not reconfigure the service.
- The program does not extract API keys from history. It uses the variable names defined in the example profile. Do not attach your history to a chat. Before sharing a report, consider redacting personal paths.

If a model has several quantizations, the program first looks for an exact match with the server ID. If two variants remain equally suitable, it stops at the list of candidates. A single model-family match is marked `family` in the report. The program does not infer model quality from usage frequency.

Once the configuration is complete, test one service at a time with `python3 smoa.py probe mac.json`, then use `python3 smoa.py run mac.json --prompt-file request.md`. The probe loads weights and stops services. Unlike discovery, it requires the actual engines to be installed.

## Quick demo

Run the demo from the extracted `smoa` directory on macOS or Linux, with Python 3.11 or later and Git. No additional packages are required.

```bash
python3 smoa.py demo --out ipm-demo
python3 -B -m unittest -v
```

The demo uses a fixed example and simulated local HTTP services. The processes, shutdown and startup sequence, files, checks, and commit in the clone are real. In the example, two exporters drop zero values. After the first change, five of six checks pass. The second investigation finds the remaining CSV case, and the second change brings the total to six of six. The [example directory](docs/example/) contains the reports from a completed demo run.

To use your own models, configure the machine once. For each task, run the following command from the program directory.

```bash
python3 smoa.py run mac.json --prompt-file request.md
```

Alternatively, write the prompt in the shell with `--prompt "Fix the loss of zero-duration events"`, or pass a multiline prompt through standard input with `--prompt-file -`. In a terminal, with no prompt options and no `brief` field in the configuration, the program asks for the initial request once. Explicit prompts take precedence over the legacy `brief` field. Each run prints its output directory. Use `--out` to choose a new directory outside the project.

## The method's parabolic path

![Investigation, Plan, and Make across descriptive, prescriptive, analytical, and synthetic dimensions](docs/quadrants.svg)

**I-P-M means Investigation → Plan → Make.** The horizontal axis runs from descriptive to prescriptive. The vertical axis runs from analytical to synthetic. Investigation moves from breaking down questions to bringing the findings together. Plan reviews those findings and develops a design synthesis. Make turns the design into concrete actions. The upper-left area is shared by the end of Investigation and the beginning of Plan, so the four areas correspond to three phases.

| Phase | Operation | Deliverable |
| --- | --- | --- |
| Investigation · Investigator | Breaks the request into questions. Develops a thesis and antithesis, looks for supporting evidence and counterexamples, and identifies established facts and open questions. Leaves the design decision to the Planner. | `investigation.md` |
| Plan · Planner | Reviews the evidence in the repository, distinguishes constraints from assumptions, and develops a design synthesis. Critical review and the decision remain in the same Plan session. | `plan.md` |
| Make · Maker | Opens a new Build session. Breaks the decision into actions, changes the code, and records the work performed. | `maker.md`, diffs, and checks |

Investigation breaks down questions; Make breaks down actions. This distinction keeps a list of possible solutions from becoming the plan before the problem has been verified.

The thesis and antithesis are two reasoned positions in the same document. The code checks that the document contains the expected sections and that each section has text. Assessing the strength of the evidence remains the Planner's responsibility. If a required heading is missing or a section is empty, the partial result is saved in a `*.incomplete.md` file and the sequence stops.

### Six OpenCode sessions

OpenCode runs one session per phase in each cycle. The model profile assigned to a session can be changed in `sequence`. [MODELS.md](docs/MODELS.md) maps the diagram's areas and the six sessions to illustrative model families and local engines.

| Phase | OpenCode agent | Added to the original prompt |
| --- | --- | --- |
| I1 | plan | Investigation instructions |
| P1 | plan | Investigation I1 |
| M1 | build | Plan P1 |
| I2 | plan | M1 diffs, new files, and test results |
| P2 | plan | Investigation I2 |
| M2 | build | Plan P2 |

**I2 is the review.** The first solution becomes a hypothesis to test. I2 can read the updated repository. It sees the changes and results directly, without inheriting the discussion that produced the first plan. If everything works, P2 can prescribe validation alone, and M2 can finish without changing a line. The second cycle still runs to completion.

By default, both Investigation-to-Plan transitions are delegated to the agents. To intervene only after I2, add `--review-second` in a terminal. With the service stopped, you can write a clarification or press Enter to delegate. Only P2 and M2 receive any note you provide.

### What happens when no model is loaded

The sequence `I1 → P1 → M1 → I2 → P2 → M2` is defined in Python. Agents do not select the next phase and are not tasked with replacing the service that is running them.

1. The supervisor acquires a per-user lock for the entire run. Before each launch, it checks the configured ports. If a port is occupied, it stops without terminating unrelated processes.
2. It starts the service in the foreground in a dedicated process group. It loads weights through the engine's own mechanism and checks the available status information. If loading fails or the model's identity remains ambiguous, it interrupts the transition.
3. It starts a new OpenCode session with an explicit agent and model. It saves the deliverable in the cycle directory.
4. It shuts down the service's process group and waits for it to disappear. It checks the ports again before proceeding. After a timeout, it can force termination of only the process group it started.
5. With the service stopped, after each Maker, it calculates the diff and runs the test commands. Failed checks after M1 inform I2. After M2, they cause the run to fail, with no automatic commit or third cycle.

The initial profile entails six startups and six shutdowns. For simplicity, the supervisor also restarts oMLX between M1 and I2, and Unsloth between P2 and M2. This prevents reuse of process memory and caches between those phases. Startup and shutdown times can be measured from the log.

### Limiting token use

The supervisor uses management APIs only. It sends no warm-up prompt. There is no additional agent supervising the others. Each role receives the original prompt and the directly relevant deliverable. Raw M1 material is sent only to I2, with a limit of 7,000 characters for each of the three attachments. Complete files remain in the run directory. For very long diffs, I2 can inspect the clone.

Six sessions can produce more than six inference requests. OpenCode can call tools and perform auxiliary tasks. Before running a real project, check providers, models used for titles and summaries, subagent permissions, and warm-up options. The `prompt_chars` field counts characters in the initial instructions; it does not measure total tokens. Token savings have not been measured with real models.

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
| DwarfStar | `ds4-server -m` with an explicit GGUF in its working directory | A running process and the ID available in `/v1/models`. The file selected at startup remains the source of the weights' identity. |

Launch options, endpoint responses, and key permissions may vary by version. In particular, Studio verification requires a verifiable path. The prototype stops on versions that report only a short name. Check for services started at login, preloaded models, or other clients using the same engines. The supervisor controls its own process groups and configured endpoints. It does not directly measure the amount of memory released and cannot control independent external processes.

Weight variants and context length matter as much as the model name when assessing memory requirements. See [choosing actual local variants](docs/MODELS.md#choosing-actual-local-variants) for the example profile settings and their limits.

### Testing engines without inference

```bash
python3 smoa.py probe mac.json --out engine-check
```

`probe` goes through the same six configurations and shuts down each service without invoking OpenCode, generating text, or modifying a repository. It is optional. With `run`, loading happens at every phase regardless. A successful `probe` verifies service control. OpenCode's behavior must then be tested with a real task.

## Reading a run's output

`request.md` stores the initial request. `cycle-1/` and `cycle-2/` contain each cycle's three deliverables. `events.jsonl` records phases, profiles, timings, and outcomes. `M1.checks` and `M2.checks` contain individual check results. The log's `failed` field counts failed commands. `M1.diff` and `M2.diff` are cumulative relative to the initial revision. New, untracked files are listed in the corresponding `.untracked` files.

Use trusted configurations and repositories. The clone separates task files; it does not isolate processes from the operating system. Limit OpenCode permissions to the project, avoid remote providers, and keep secrets out of prompts, which are passed to the client as process arguments. After an interruption, the program leaves logs and the clone's state available. Automatic recovery after an unexpected stop is not implemented.

**Prototype status.** The menus and installation have been tested in a simulated terminal on Linux. Offline tests used synthetic home directories, histories, and weight files, including a complete two-cycle run with simulated CLIs and services using the generated configuration without changes. Real engines, installed profiles, and actual memory release still need to be tested.

## References for checking versions

- [zsh history formats](https://zsh.sourceforge.io/Doc/Release/Options.html) and the [Hugging Face cache](https://huggingface.co/docs/huggingface_hub/guides/manage-cache).
- [OpenCode CLI](https://opencode.ai/docs/cli/), [agents](https://opencode.ai/docs/agents/), [providers](https://opencode.ai/docs/providers/), and [configuration](https://opencode.ai/docs/config/).
- [Unsloth Studio and CLI](https://github.com/unslothai/unsloth/blob/main/README.md) and [CLI inference management](https://github.com/unslothai/unsloth/blob/main/unsloth_cli/_inference.py).
- [oMLX CLI](https://github.com/jundot/omlx/blob/main/README.md), [management API](https://github.com/jundot/omlx/blob/main/docs/admin-api.md), and [model status](https://github.com/jundot/omlx/blob/main/omlx/server.py).
- [DwarfStar server](https://github.com/antirez/ds4/blob/main/docs/SERVER.md) and [supported models](https://github.com/antirez/ds4/blob/main/docs/MODELS.md).
