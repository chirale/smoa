# Local setup utilities

The generated setup prompt supplies the absolute Python and `smoa.py` paths,
the setup script's actual path, its working directory, and literal argument arrays.
Run the arrays directly with stdin closed. No shell activation is necessary.

| Command | Purpose |
| --- | --- |
| `backup-setup CONFIG` | Preserve existing configuration and report before investigation. Creates private `.bck`, `.1.bck`, `.2.bck`, … siblings without overwriting a backup. |
| `machine-info` | Read bounded local hardware metadata (OS, architecture, processor, memory and CPU/GPU cores) as JSON. Starts no inference. |
| `discover --inventory-only --summary --no-history --repo PROJECT` | Compact inventory of installed executables, local model weights and OpenCode routes without creating files or starting inference. |
| `discover --config TEMPLATE --no-history --repo PROJECT --out CANDIDATE --json --summary` | Produce a complete candidate/report on disk and compact JSON diagnostics on stdout. |
| `validate-setup CANDIDATE --report REPORT --json --defer-auth` | Recheck files, executables, weights, routes and credential-reference structure; defer credential availability to the Python runtime. |
| `publish-setup CANDIDATE --report REPORT --out CONFIG --replace-existing --defer-auth` | Revalidate with deferred authentication, preserve numbered backups and publish the configuration/report pair. |
| `serve [ENGINE_OR_PROFILE] --config CONFIG` | Read the saved configuration, resolve only necessary choices and run the selected server in the foreground. The user runs this after publication. |
| `launcher-check CONFIG` | Validate a saved pair and display hardware, models, engines and candidate I/P/M roles. Starts no inference. |
| `credentials --config CONFIG --repo PROJECT` | Terminal-only selection of documented defaults or hidden personal-key input into native macOS Keychain. Runs before the assistant handoff. Never run this interactive command through chat tools. |
| `credential-probe --engine ENGINE --port PORT --default` | Bounded GET checks of an already running loopback service using its documented public client value. Use `--key-env NAME` instead for a Keychain/environment reference. No service lifecycle or inference. |

Personal keys are resolved by SMoA from the environment or native macOS Keychain,
including OpenCode `{env:NAME}` references. Never ask for key values or permanent
shell exports in chat. Terminal setup offers both Unsloth and oMLX regardless of
installation or activity. Read `credential_choices`: public defaults are user
preferences for each engine, independent of whether it is present or running.
Reuse preferences when compatible; terminal setup reoffers a failed saved choice
so the user can retain it or enter a personal key. Verification is specific to the recorded port;
when discovery finds a different port, retain the preference but verify anew.
Only `verified` proves past successful API access; `unverified` means the service
was offline, rejected access, or returned an unsupported response. These outcomes
do not block the remaining credential menus or prompt generation. Recheck a known
active endpoint without stopping the assistant's server.
No health-only result proves authentication. A selected offline default may be
carried into a template as `auth_default`, clearly noting that runtime access is
unverified; do not turn a rejected response into a successful choice.
Do not ask authentication questions in the assistant session, including after a
failed optional probe. Preserve existing nonsecret references and terminal
preferences. Use `--defer-auth` for validation/publication; only credential
availability can be pending, never malformed references, paths or model bindings.
`valid=true` can coexist with `configured=false` in an auth-only discovery report;
`deferred_auth` identifies profiles the Python runtime must check. The runtime
handles any necessary hidden key input and saves only updated references.

Public values: Unsloth `not-needed` is a client placeholder, not a default password;
it requires keyless **full** access (the default policy is off). Merely chatting
in Studio does not prove access to its management API. See the [API guide](https://unsloth.ai/docs/basics/api)
and [keyless policy](https://github.com/unslothai/unsloth/blob/main/studio/backend/utils/keyless_api_access.py).
oMLX defaults to no server key, with `omlx` only a client
placeholder (its OpenCode integration can omit `apiKey`); DwarfStar `dsv4-local`
is just a client placeholder. DFlash uses its host engine's authentication.
Standalone Splash supports optional API-key authentication and defaults to no key
on loopback; when launched by oMLX, its internal key is managed automatically.
SMoA has no direct Splash runtime, so do not ask for a separate Splash key for
the oMLX integration or infer standalone compatibility from the command name.
The terminal shows source URLs and conditions. Bind `auth_default` to the exact
selected route; otherwise keep `key_env`/`opencode_auth` references. SMoA supplies
keys to each subprocess in memory and does not export them into the parent shell.
Existing plaintext provider/settings files and backups are not automatically
migrated or erased. Static setup validation is separate from these live GET checks.

`launcher-check` also displays incomplete profiles and their blockers. Use
`--details` for paths/routes and `--inventory` for unselected saved entries.
`--html PATH.html` saves a self-contained offline card from the same snapshot;
`--json` prints that snapshot. These views reuse the current selected-file
validation without repeating discovery. Unknown metadata is not evidence that
weights are absent. Exit `1` means setup issues; exit `2` means an export error.

For focused discovery, pass known directories with `--models PATH`, executable
paths with `--bin SERVICE=PATH`, and OpenCode configuration paths with
`--opencode-config PATH`. Bind choices using `--select PROFILE=WEIGHTS` and
`--route PROFILE=PROVIDER/MODEL`. Supply a documented project verification
command with `--check COMMAND`. Each check is parsed into arguments, without
a shell; do not use pipes or redirects. Read `discover --help` only when an option
is unclear. Read other documentation only for a specific unresolved issue.

Before describing an engine as missing, read `binary_candidates`,
`executable_search_truncated`, `executable_search` and `omitted` in the summary.
An engine flag such as `dwarfstar_missing` means no executable was selected; it alone does
not prove that the engine is absent. Describe existing candidates as **candidate
found, needs confirmation**. If no candidate is visible and the search or summary
is incomplete, say **not found within the searched scope** and state the limit.
Even a complete bounded scan describes only its recorded roots, not every
possible installation location. Use these descriptions in the user's language.

Inspect reported candidate paths and relevant omitted entries before asking the
user to locate an engine or starting a broader search. Check file type, execute
permission and whether a candidate is `ds4-server` rather than the `ds4` client;
presence alone does not establish runtime usability. A unique candidate can stay
unselected when an unrelated home directory caused the overall scan to truncate.
Keep confirmation for ambiguous candidates; do not force a binding to clear a flag.

If DwarfStar's executable is unresolved, use repeatable `--engine-dir PATH`
with a known installation directory. These explicit roots replace the fallback
home search, not PATH lookup or explicit `--bin` choices. They can be anywhere
accessible, including outside home; no directory name such as `AI` is assumed.
An explicitly supplied directory link is resolved once, while internal links
cannot broaden the scan outside its root. The report distinguishes executable
candidates, matching files without execute permission and incomplete searches.
Inspect the reported limit/cause instead of treating a truncated scan as absence.
Locate `ds4-server` separately from large GGUF weights; disk-usage tools are not
required for this metadata-only lookup and nothing found is executed.

Start with summary output. It includes totals and omitted-item counts so a
bounded view cannot be mistaken for a complete inventory. Read only the needed
fields from the candidate's full report when choices were omitted. For an
inventory-only scan, capture a full result without `--summary` into a local
scratch file when necessary, then inspect selected fields; avoid printing it
all into the conversation. Reuse unchanged findings rather than repeating scans.

## Commands in PATH and mounted applications

Discovery inventories exported PATH commands independently of OpenCode routes,
shell history and selected profiles. `splash` is also looked up explicitly as an
unclassified command; its name does not establish that it is an inference engine.
Use repeatable `--command NAME` to find any named command even when a summary or
scan is truncated. `--path-dir DIRECTORY` adds directories before the current
PATH. Append the prompt's `path_arguments` to discovery commands: these preserve
the originating terminal's directories even if Studio has a different PATH.

The full report's `command_inventory` records paths, precedence, shadowing and
link targets. `available` here means executable file metadata, not a successful
runtime check. Aliases and functions in the parent shell are not inherited by
Python. If a highlighted command cannot be located, ask for `whence -w -- NAME`
and `whence -p -- NAME` from that original zsh shell. These identify resolution
without executing the command. Do not source startup files or launch unknown
commands merely to identify them.

The `installations.omlx` records distinguish an existing wrapper from its usable
target. `missing_mount_target` plus a `/Volumes/...` target identifies an absent
mounted dependency; it is not evidence that oMLX was never installed. A healthy
alternative can still be selected while the broken wrapper remains visible.
`mount_point` is the required path, not proof that the volume is mounted or a
guess at the DMG filename.

When a selected component requires an unmounted image, locate the exact existing
DMG using known user paths or a focused file search. If the image or permission
to mount it is unclear, ask one targeted question. With authorization for that
known image, check local tool help and attach it read-only without opening Finder
or the app, for example:

```text
["/usr/bin/hdiutil", "attach", "-readonly", "-nobrowse", "-noautoopen", "-plist", "/absolute/path/to/verified-image.dmg"]
```

This example is an argument array, with a placeholder image path. Read the actual
mountpoint from the plist; do not assume the former `/Volumes` name was reused.
Reinspect the CLI and update only the candidate's verified path if needed.
Mounting is separate from launching the app or starting inference. Report the
mount dependency in the handoff so the user knows it must be available on later
runs; never detach a volume hosting the active assistant. A persistent installation
is an option, not a prerequisite for recognizing a mounted CLI. The discovery
utilities themselves never mount, install or launch anything.

References: [zsh command lookup](https://zsh.sourceforge.io/Doc/Release/Shell-Builtin-Commands.html),
[hdiutil manual](https://keith.github.io/xcode-man-pages/hdiutil.1.html).

Read shell history only after permission for this operation. Replace
`--no-history` with `--with-history`, or with repeatable `--history PATH` for
explicit files. History supplies hints, never commands to execute; the collector
keeps relevant paths/ports/model IDs and excludes original lines and credentials.
The user can save pending zsh history with `fc -AI` in their original terminal.

Search limits are inventory boundaries, not proof that an engine is absent.
Use the known installation/model paths to narrow a subsequent scan. Keep the
assistant's own model service running during setup. Resolve missing facts in
that same assistant and write the validated configuration there. Do not end with
a setup questionnaire. After successful publication, return only the exact
`serve_argv` command with safe POSIX quoting. `serve` reads the saved `mac.json`,
asks only necessary service/authentication questions, prints the server PID and
waits in the current terminal; Ctrl+C stops its owned process group. An already
active service is checked without taking ownership or stopping it. Do not run
`serve` during assistant setup. `install_prompt.zsh` takes no arguments and only
repeats preparation and prompt generation; it does not run inference or calibrate.
