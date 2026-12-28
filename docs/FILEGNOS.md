# Find local AI applications and models with Filegnos

SMoA reads the existing [Filegnos](https://github.com/chirale/filegnos)
index on Linux and macOS. It can find an application outside PATH
and weights outside the usual cache directories if Filegnos has indexed
them. Inventory needs no project, OpenCode configuration, credentials or
shell history. SMoA manages inference only on Apple Silicon with Metal.

## Guided setup

Run the launcher without arguments in an interactive terminal from the
SMoA checkout. Press Enter or answer no to stop before preparation.

| Platform | Command | Result |
| --- | --- | --- |
| Linux | `sh ./install_prompt.sh` | Install the CLI and show indexed applications, model formats and coverage. |
| macOS | `zsh ./install_prompt.zsh` | Install the CLI and show the inventory. On native Apple Silicon, also validate local profiles. |

The launcher checks the installed CLI, prepares Filegnos and offers a
single list of existing AI directories that lack coverage or have changed
at the root. Enter skips scanning. Approval lets Filegnos index the displayed
directories recursively, preserving exclusions and leaving global enrichment
off. The local inventory then lists up to 20 applications and 20 models.

Candidates include configured oMLX and Ollama model directories, Hugging
Face caches, Studio exports, `~/AI`, `~/Models` and directories containing
recognized commands on PATH. This list cannot locate every custom installation.
Supply additional paths with `--scan`. The whole existing index remains
searchable regardless of the location of new scans.

On Apple Silicon, setup also checks the project and OpenCode routes,
and validates any new candidate before publication. Authentication is
deferred to the selected service at runtime. See the
[local setup utilities](../tools/SETUP.md) for exact commands.

## Direct commands

From the SMoA checkout, run these commands with Python 3.11 or later.

```sh
python3 -B smoa.py filegnos-prepare
python3 -B smoa.py inventory --summary
python3 -B smoa.py inventory --json
```

- `filegnos-prepare` first tries the current interpreter, then a Filegnos
  virtual environment exposed on PATH and finally the SMoA-managed
  environment at `~/.local/share/smoa/filegnos-venv`. If needed it creates
  that environment and installs the bundled Filegnos 0.2.0 wheel with
  pip offline. SMoA checks its SHA-256 digest before installation and leaves
  the system Python unchanged. Existing compatible clients keep their version.
  The JSON response gives the absolute `python` path to use next,
  `installed` for this invocation, `service` (`started` or `reused`) and
  `indexed_roots` as a count. Later inventory commands can also locate
  the managed interpreter automatically.
- If the private endpoint at `~/.filegnos/run/index.sock` is missing,
  preparation starts `python -B -m filegnos serve --enrich-batch 0` in
  the background under the current account. It checks API v1 and index
  schema v1. Normal preparation leaves existing endpoints in place, scans
  no directories and requests no enrichment. A compatible service you
  already run keeps its own settings.
- `filegnos-check` only tests connectivity and API version. If the check
  fails, inspect the reported client or service error. For an existing
  unresponsive endpoint, check its owner, permissions and Filegnos process
  before retrying.
- `inventory` prints all matches. Use `--json --summary` for a compact
  report with `totals` and `omitted`. Remove `--summary` to see full rows,
  metadata and coverage details. Paths in the output may be private.
- `prepare-setup` combines preparation, optional scanning, inventory and
  profile setup. Add `--install-cli` to install the per-user command or
  `--inventory-only` to skip profiles. `install` uses the same inventory
  and profile checks with an already running service.
- `--no-scan` uses existing checkpoints. `--scan DIR` authorizes one
  recursive metadata scan and replaces all suggestions. Repeat it for
  additional directories. Noninteractive runs perform no implicit scans.

## Recover an incompatible installation

The launcher and interactive `filegnos-prepare` check a stopped default
SQLite index and its extractor version before starting a writer. With a
running service they check the API and the index schema reported by that
service. An incompatible extractor, unknown schema, orphaned SQLite files,
unusable endpoint or incomplete managed environment can trigger a recovery
offer. An empty index or incomplete model coverage alone does not trigger
a reinstall.

1. Review the paths in the terminal. The default index is shared by the
   whole account. Stop Filegnos and other processes using the index before
   proceeding. SMoA never kills an existing service.
2. Press Enter to cancel or type `REINSTALL` to approve the backup and
   clean install. Piped input cannot approve recovery. The backup is a
   new private `~/.smoa-filegnos-backup-*/` directory. It preserves the
   original locations relative to your home for the following items when present.
   - `~/.filegnos/index.sqlite` and its `-wal`, `-shm` and `-journal` files
   - stale `~/.filegnos/run/index.sock` and `index.sock.dgram` endpoints
   - `~/.local/share/smoa/filegnos-venv/`
3. SMoA creates a fresh managed environment with the bundled Filegnos
   wheel, starts the service and verifies the new index. The old
   database stays in the backup even if installation fails. The new
   index starts empty. Choose which directories to index again. If a
   `PYTHONPATH` override hides the newly installed client, use a terminal
   without that override before retrying.

Recovery refuses live or unverifiable endpoints, linked paths and an
environment in use by the launcher. It checks SQLite locks and requires
stale sockets to refuse connections. Run the launcher from outside the
managed environment using a separate Python interpreter. Custom databases,
external Python installations, project files and SMoA profiles stay in place.

To undo, stop Filegnos and all users of the index. Move any replacement
state into a separate private backup. Move the original database and all
its sidecars back together and return the old environment to its original
location. Leave the old sockets in the backup. Start the compatible
Filegnos version to create fresh endpoints.

## Empty, incomplete or outdated indexes

`filegnos.checkpoint_count` counts all indexed roots. A zero count means
the index is empty. The full report lists known `coverage_gaps` with paths
and reasons. The summary gives their count. A checkpoint can omit files
added later even when it reports complete coverage.

For a missing or changed subtree, select the narrowest known directory.
For example, after installing DwarfStar and oMLX weights under the following
directories, refresh both and inspect the resulting inventory.

```sh
python3 -B smoa.py prepare-setup --inventory-only \
    --scan "$HOME/AI/ds4-nano-best" --scan "$HOME/.omlx/models" \
    --filegnos-db "$HOME/.filegnos/index.sqlite"
python3 -B smoa.py inventory --json
```

Pass the exact path to the running service's database with `--filegnos-db`
if it differs from the default. Filegnos API v1 omits the database path.
SMoA compares checkpoint generations and scan times before and after the
update. Two empty indexes are indistinguishable, so a reused empty service
requires terminal confirmation of the database or an explicit path.

Review the owning root when a targeted scan could expand outside the
approved directory. Existing exclusions still apply. New files deep in a
tree may leave the root timestamp unchanged. Use `--scan` for a deliberate
refresh or manage a separate Filegnos watch. SMoA does not start a watcher.
For a manual scan, use the interpreter returned by `filegnos-prepare`
and replace `DIRECTORY` with the absolute path. For a custom database pass
`--db DATABASE` before `scan` or `enrich`.

```sh
filegnos_python='/absolute/path/from/the/python/field'
"$filegnos_python" -B -m filegnos scan "DIRECTORY" --enrich 0 &&
    "$filegnos_python" -B smoa.py inventory --summary
```

The explicit zero limits this update to indexing. For richer metadata,
including parsed headers and model store identities, authorize enrichment
separately. A command such as `"$filegnos_python" -B -m filegnos enrich --limit 100`
can process pending files **across the entire database**. Repeat inventory
after the update. The launchers never index a home directory or drive by
default.

## What SMoA reads

SMoA checks Filegnos root generations around each inventory. If a root is
added, removed or rescanned during the query, retry after the index settles.
Automatic inventory keeps usable results alongside coverage warnings.
The portable `inventory` command never walks the home directory, runs a
candidate executable or starts inference.

### Applications and inference engines

Filegnos owns the catalog of command names, aliases and roles. Its
`engines` query lists indexed server candidates, CLIs, agents, clients,
graphical applications and unclassified commands. It returns the file
identity recorded at the scan and leaves compatibility unknown. To inspect
the raw candidates on a running Filegnos 0.2.0 service, use its interpreter.

```sh
"$filegnos_python" -B -m filegnos request '{"jsonrpc":"2.0","id":1,"method":"engines","params":{"limit":20,"offset":0}}'
```

SMoA checks `capabilities.methods` at the start of the inventory. It requests
one page at a time and reduces the page size if necessary. On older API v1
services, Filegnos' compatibility adapter uses filtered searches of saved
program entries. If the installed client predates the adapter, SMoA loads
the two discovery modules from the same verified wheel. The running service
and the existing database stay in place. A failed or malformed `engines`
response is reported without retrying through the older search method.

SMoA checks the path, current file identity, execute permission, supported
command and role. It also checks oMLX shims for unavailable targets.
For DwarfStar, `ds4` is a CLI and only `ds4-server` is eligible for automatic
selection. An unfamiliar family can appear in inventory before SMoA supports
launching it. The host flag `runtime_supported` describes platform support.
Inventory leaves `runtime_verified` false.

During profile setup, explicit `--bin` bindings take precedence. SMoA
resolves local commands in the caller's environment before using a unique
eligible indexed candidate. For multiple remaining candidates, pass
`--bin SERVICE=PATH`. Only manual `discover` can request Filegnos' separate
bounded metadata lookup for an unresolved DwarfStar installation. Use
`--no-home-search` to skip the default home fallback, or `--engine-dir DIR`
to request specific roots. Neither this lookup nor the directory suggestions
in setup write to the index. Only an approved scan updates it.

### Matching models to engines

Each engine lists `model_formats`. Each complete
standalone model lists `format_candidates` across the full index, even
in a truncated preview. A GGUF can be a format candidate for DwarfStar,
llama.cpp and Unsloth. A safetensors directory can match oMLX, MLX LM,
vLLM and Unsloth. The list excludes unavailable wrappers, GUI launchers,
clients such as OpenCode and incomplete weights. A `splash` command stays
unclassified. Architecture, build options, quantization and memory limits
can rule out a format match at runtime. Only a separate, validated local
route can become a managed profile.

**Models.** SMoA groups GGUF shards and safetensors directories. Automatic
inventory flags missing `config.json` files in safetensors directories and
keeps those entries out of profile selection. It can show
Ollama weights linked to installed manifest tags as inventory-only entries.
`store_engine_present` indicates whether an executable Ollama CLI was indexed.
With the full Filegnos client, a metadata-only checkpoint can also provide
tags. SMoA uses the Filegnos parser for bounded reads of indexed manifests
and GGUF headers under the same checkpoint, without writing enrichment.
Incomplete downloads and auxiliary files cannot establish a usable model.
Explicit GGUF selections can check sibling names for the same shard group.
For eligible rows SMoA reuses saved observations of the architecture,
GGUF file type or configuration quantization.
The same SMoA catalog maps numeric file types to labels. Filegnos does not
record whether a configuration field came from `quantization_config` or
`quantization`, so the report attributes these fields to Filegnos.

- The client checks the regular file's device, inode, size, modification and
  change timestamps, and read access. It resolves permitted snapshot links
  and checks the actual blob, including extensionless GGUF files.
- A complete GGUF parse or a bounded partial parse with useful header fields
  can avoid both signature and metadata reads. The latter remains marked
  `partial`. Pending, stale, failed and unusable observations require
  local checks. The file type and the optional quantization version are
  distinct. Filegnos v1 does not expose `general.quantization_version`.
  SMoA leaves it unset instead of substituting the container version.
- SMoA reuses a complete JSON parse of a model configuration. It still reads
  configuration links whose extensionless blobs lack JSON analysis, and
  safetensors shard maps whose `weight_map` is absent from the API.
  Setup validation queries Filegnos again and checks the selected weights
  against current files.

**Profile discovery.** `discover --inventory-only --no-history` adds PATH,
engine settings, local provider routes and project checks. Explicit
`--bin` choices and ordinary command lookup take precedence. A unique
eligible indexed command can fill an unresolved binding. If DwarfStar still
has no eligible candidate, manual discovery can run a bounded executable search.
Automatic setup disables the recursive home fallback.
Use `--engine-dir` to narrow indexed application matches and the DwarfStar
fallback search. Passing `--models` or `--select` switches model discovery to
scoped checks. Missing, stale, excluded or incomplete coverage of a requested
model directory can block those checks. Unrelated gaps in default locations
remain warnings. Confirm the selected paths before refreshing roots.

## Historical model inventory benchmark

These measurements cover `model_inventory.scan` on Linux. They exclude
application discovery, the portable `inventory` command and the launchers.
On an existing Hugging Face cache, the indexed client returned the same
seven models in **10.5 ms**, down from **197.8 ms** with the scanner in
SMoA `dab9fbd`. This was a **94.7% reduction** in median repeat time.

| Eight paired trials | Median repeat | Directory listings | GGUF opens | Config opens |
| --- | ---: | ---: | ---: | ---: |
| Historical SMoA | 197.794 ms | 21 | 4 | 10 |
| Filegnos service | 10.480 ms | 0 | 0 | 5 |

Both variants agreed on paths, formats, structural completeness, byte counts,
architectures and quantization codes. One optional GGUF quantization version
was absent from Filegnos v1. Including the initial scan, enrichment and service
startup raised the median to 230.6 ms, compared with 198.8 ms for the historical
scanner. The [raw results](filegnos-benchmark.json) store this verification in
`required_service_check`. The `experiments` array retains the earlier comparison
with the experimental client that still listed matching directories.

### Earlier comparison on the same Hugging Face cache

The cache had 147 files in 43 directories. Both backends found the same
seven models with the same formats, structural completeness, byte counts,
architectures and quantization codes. With enrichment, six records agreed
on **all scored fields**. One GGUF lacked the optional quantization version.
This is agreement against the first live SMoA scan. The existing tree has
no independent ground truth and was left unchanged.

| Paired run | First inventory (ms) | One repeat (ms) | GGUF opens | Config opens |
| --- | ---: | ---: | ---: | ---: |
| Built-in, paired with plain index | 191.0 | 188.9 | 4 | 5 |
| Filegnos without enrichment | 395.7 | 197.4 | 4 | 5 |
| Built-in, paired with enriched index | 209.7 | 210.7 | 4 | 5 |
| Filegnos with enrichment | 251.7 | 11.2 | 0 | 5 |

The scanner normally opens each of the two GGUF files for the signature
and again for header metadata. Filegnos had already read their early fields
before reaching its tokenizer array limit. Both partial records were usable.
The five configuration links pointed to blobs without parsed JSON. Each
configuration was read once. The savings of **94.7%** apply to repeat queries
against the enriched service, including its identity checks. Building the
index and starting that service increased the first inventory time by 20.1%.

### Earlier synthetic inventories

Each cell gives median elapsed milliseconds for **built-in / enriched
Filegnos**. The final column shows the Filegnos repeat time with enrichment
disabled in a separate paired run. [Full results](filegnos-benchmark.json)
include both sets of controls, timings by trial, file opens and scores.

| Records | Unrelated files / directories | First | Repeat | Refresh and query | Whole workload | Plain index repeat |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 7 | 0 / 0 | 2.7 / 202.0 | 2.6 / 7.7 | 2.9 / 101.2 | 18.6 / 341.9 | 7.5 |
| 28 | 2,000 / 40 | 11.4 / 338.9 | 11.1 / 24.5 | 11.5 / 107.9 | 80.4 / 569.6 | 25.5 |
| 28 | 20,000 / 400 | 44.3 / 2,203.8 | 40.7 / 73.5 | 41.4 / 172.2 | 296.7 / 2,735.6 | 79.9 |
| 28 | 2,000 / 2,000 | 68.9 / 774.0 | 70.5 / 27.4 | 71.7 / 108.9 | 504.7 / 1,030.7 | 25.2 |

The fixture independently declares expected paths, formats, structural
completeness, weight byte counts, architecture and quantization, including
the optional version. It covers shards, a broken header, a Hugging Face
symlink, safetensors, a missing shard in an index, an adapter and a projection
file. Both backends found all expected records without extras at first and
after refresh. Enrichment reused 24 of 28 records in the larger fixtures.
The four versioned GGUF entries lost the optional version. All other scored
fields agreed. Before refresh, Filegnos missed the new nested model in every
trial. The live scan found it.

With 28 records, enrichment reduced client GGUF opens from 44 to 8, all for
the four broken files. Configuration opens dropped from 8 to 0. Both clients
opened four shard maps. In the directory-heavy case, the built-in scanner
listed 2,031 directories and the indexed client listed 20. In the other
synthetic trees, saving reads of tiny fixtures did not offset API costs.

### Method and reproduction

Linux, Python 3.14.8, SMoA based on `dab9fbd`, Filegnos `b90afaf`. Each
pair used eight trials with new temporary homes, databases and sockets.
Each backend went first four times, including index creation. The filesystem
cache stayed enabled. The historical SMoA scanner had no saved search index.
It read the bundled `models.toml` vocabulary and scanned paths each time.
An audit of the original scanner showed 71 directory listings on both
passes over the 2,000-file, 40-directory fixture, with no database or saved
report read.

- First inventory includes the Filegnos CLI scan, optional enrichment, server
  startup and first query. A repeat is the median of five alternating pairs
  per trial, with a new client per query. Extra untimed calls count client
  directory listings and file opens. Background enrichment is disabled.
- Synthetic enrichment covers 13 priority files per group, then one new
  file on refresh. The script checks parser readiness outside timed queries.
  Existing-root enrichment processes up to 1,000 files. Timed scans reject
  fallback to a local directory walk.
- Refresh adds a GGUF under a new nested directory in the temporary fixture.
  Filegnos receives the changed directory via `scan --changed`. The built-in
  scanner walks the tree again. The separate stale probe is untimed.
- The whole workload sums first inventory, five repeats and the refreshed
  inventory within each trial, then takes the median. Percentage savings
  use `100 × (1 − Filegnos time / built-in time)`. Queries call
  `model_inventory.scan` directly and exclude unrelated setup, inference
  and SMoA interpreter startup. Filegnos scan and refresh include CLI startup.

The development benchmark loads the original scanner only from an explicit
directory and verifies its digest. Both implementations use the same catalog.
The installed program does not include this tool. To compare the current
client with the historical scanner, run these commands from a checkout
containing commit `dab9fbd`, with Filegnos next to it. Omit `--enrich` to
test plain metadata.

```bash
export PYTHONPATH=../filegnos
export PYTHONDONTWRITEBYTECODE=1
old=$(mktemp -d)
git show dab9fbd:model_inventory.py > "$old/model_inventory.py"
python3 -B -m unittest -v test.test_filegnos_integration test.test_portable_inventory test.test_setup_index
python3 -B tools/benchmark_filegnos.py --baseline "$old" --enrich --trials 8 --groups 1 --noise 0
python3 -B tools/benchmark_filegnos.py --baseline "$old" --enrich --trials 8 --noise 2000
python3 -B tools/benchmark_filegnos.py --baseline "$old" --enrich --trials 8 --noise 20000
python3 -B tools/benchmark_filegnos.py --baseline "$old" --enrich --trials 8 --noise 2000 --files-per-dir 1
```

For an existing model store, choose a directory you can inspect. This mode
skips the change test and omits the root and model names from JSON output.

```bash
python3 -B tools/benchmark_filegnos.py --baseline "$old" --enrich --trials 8 --existing-root "$HOME/Models"
```
