# Local setup utilities

The generated setup prompt supplies the absolute Python and `smoa.py` paths,
the launcher's actual path, its working directory, and literal argument arrays.
Run the arrays directly with stdin closed. No shell activation is necessary.

| Command | Purpose |
| --- | --- |
| `backup-setup CONFIG` | Preserve existing configuration and report before investigation. Creates private `.bck`, `.1.bck`, `.2.bck`, … siblings without overwriting a backup. |
| `machine-info` | Read bounded local hardware metadata (OS, architecture, processor, memory and CPU/GPU cores) as JSON. Starts no inference. |
| `discover --inventory-only --summary --no-history --repo PROJECT` | Compact inventory of installed executables, local model weights and OpenCode routes without creating files or starting inference. |
| `discover --config TEMPLATE --no-history --repo PROJECT --out CANDIDATE --json --summary` | Produce a complete candidate/report on disk and compact JSON diagnostics on stdout. |
| `validate-setup CANDIDATE --report REPORT --json` | Recheck files, executables, weights, routes and credential references; exit 0 means statically valid. |
| `publish-setup CANDIDATE --report REPORT --out CONFIG --replace-existing` | Revalidate, preserve current files in numbered backups and publish the configuration/report pair. |
| `launcher-check CONFIG` | Validate a saved pair and display hardware, models, engines and candidate I/P/M roles. Starts no inference. |

For focused discovery, pass known directories with `--models PATH`, executable
paths with `--bin SERVICE=PATH`, and OpenCode configuration paths with
`--opencode-config PATH`. Bind choices using `--select PROFILE=WEIGHTS` and
`--route PROFILE=PROVIDER/MODEL`. Supply a documented project verification
command with `--check COMMAND`. Each check is parsed into arguments, without
a shell; do not use pipes or redirects. Read `discover --help` only when an option
is unclear. Read other documentation only for a specific unresolved issue.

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
that same assistant and write the validated configuration there. The final
handoff is the exact launcher command for the user to run manually.
