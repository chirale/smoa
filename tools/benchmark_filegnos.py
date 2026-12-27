#!/usr/bin/env python3
"""Compare model inventories with an isolated, real Filegnos server.

From SMoA, with Filegnos installed or its checkout on PYTHONPATH:
    old=$(mktemp -d)
    git show dab9fbd:model_inventory.py > "$old/model_inventory.py"
    PYTHONPATH=../filegnos python3 -B tools/benchmark_filegnos.py --baseline "$old" --noise 5000
    PYTHONPATH=../filegnos python3 -B tools/benchmark_filegnos.py --baseline "$old" --noise 5000 --enrich

The historical scanner and the current adapter use the same local model catalog.
Each trial uses a private home and a new database. Alternate which backend runs
first, including index construction. "Cold" includes the Filegnos CLI scan,
server startup and first query, without flushing OS filesystem caches.
The workload adds --repeats warm queries, then one query after a known change
(including targeted refresh). The stale probe is separate from the workload.
With --existing-root, measure only first and repeated inventories. Compare
against the first baseline scan and never add or change a file in that tree.
"""

import argparse
from contextlib import contextmanager
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import signal
from statistics import median
import struct
import subprocess
import sys
import tempfile
from time import perf_counter, sleep
from unittest.mock import patch

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import model_inventory
from filegnos_inventory import Filegnos


CLI = [sys.executable, "-B", "-m", "filegnos"]
BASELINE_SHA256 = "f17652880663b80978f04b6691078747470c8468ca84d53dcb5c02308b354de2"
# Filegnos prioritizes the six GGUF files, one blob, three configs and
# three safetensors per group over unrelated text. Budget one more on refresh.
PRIORITY_FILES = 13


def load_baseline(directory):
    """Keep the original scanner external and tie the results to the tested revision."""
    path = directory.expanduser() / "model_inventory.py"
    if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != BASELINE_SHA256:
        raise ValueError("--baseline must contain model_inventory.py exported from SMoA dab9fbd")
    spec = importlib.util.spec_from_file_location("baseline_model_inventory", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.scan


def string(value):
    return struct.pack("<Q", len(value)) + value


def gguf(version=None):
    fields = [string(b"general.architecture") + struct.pack("<I", 8) + string(b"llama"),
              string(b"general.file_type") + struct.pack("<II", 4, 15)]
    if version is not None:
        fields.append(string(b"general.quantization_version") + struct.pack("<II", 4, version))
    return b"GGUF" + struct.pack("<IQQ", 3, 0, len(fields)) + b"".join(fields)


GGUF = gguf()
VERSIONED = gguf(2)
TENSOR = string(b'{"w":{"dtype":"U8","shape":[1],"data_offsets":[0,1]}}') + b"x"
QUANT = {"file_type": 15, "label": "Q4_K_M"}
GOOD = ("gguf", True, len(GGUF), "llama", QUANT, None)


def fixture(root, groups, noise, files_per_dir):
    expected = {}
    (root / "incoming").mkdir(parents=True)
    for i in range(groups):
        folder = root / str(i)
        folder.mkdir()
        for name in ("single.GGUF", "split-1-of-2.gguf", "split-2-of-2.gguf", "mmproj-skip.gguf"):
            (folder / name).write_bytes(GGUF)
        # Filegnos v1 omits general.quantization_version. Detect loss on reuse.
        (folder / "partial-1-of-2.gguf").write_bytes(VERSIONED)
        (folder / "bad.gguf").write_bytes(b"bad")
        expected[folder / "single.GGUF"] = GOOD
        expected[folder / "split-1-of-2.gguf"] = ("gguf", True, 2 * len(GGUF), "llama", QUANT, None)
        expected[folder / "partial-1-of-2.gguf"] = ("gguf", False, len(VERSIONED), "llama", QUANT, 2)
        expected[folder / "bad.gguf"] = ("gguf", False, 3, None, {}, None)

        repo = folder / "models--org--example"
        snapshot = repo / "snapshots/abc"
        snapshot.mkdir(parents=True)
        (repo / "blobs").mkdir()
        (repo / "blobs/opaque").write_bytes(GGUF)
        (snapshot / "linked.gguf").symlink_to("../../blobs/opaque")
        expected[snapshot / "linked.gguf"] = GOOD
        for name in ("mlx", "missing", "adapter"):
            model = folder / name
            model.mkdir()
            (model / "config.json").write_text('{"model_type":"gemma","quantization":{"bits":4}}')
            if name == "adapter":
                (model / "adapter_model.safetensors").write_bytes(TENSOR)
                continue
            (model / "model.safetensors").write_bytes(TENSOR)
            if name == "missing":
                (model / "model.safetensors.index.json").write_text('{"weight_map":{"w":"absent.safetensors"}}')
            expected[model] = ("safetensors", name == "mlx", len(TENSOR), "gemma", {"bits": 4}, None)
    for i in range(noise):
        folder = root / "noise" / str(i // files_per_dir)
        if i % files_per_dir == 0:
            folder.mkdir(parents=True)
        (folder / f"{i}.txt").touch()
    return expected


def observations(rows):
    actual = {}
    for row in rows:
        metadata = row["metadata"]
        quant = dict(metadata["quantization"] or {})
        version = quant.pop("version", None)
        actual[Path(row["path"])] = (row["format"], row["complete"], row["bytes"],
                                     metadata["architecture"], quant, version)
    return actual


def score(rows, expected):
    actual = observations(rows)
    matches = actual.keys() & expected.keys()
    return {"expected": len(expected), "missing": len(expected) - len(matches),
            "extra": len(rows) - len(matches), "exact": sum(actual[p] == expected[p] for p in matches),
            "version_mismatches": sum(actual[p][-1] != expected[p][-1] for p in matches),
            "other_mismatches": sum(actual[p][:-1] != expected[p][:-1] for p in matches)}


@contextmanager
def server():
    from filegnos.ipc import request

    proc = subprocess.Popen([*CLI, "serve", "--enrich-batch", "0"], stdout=subprocess.DEVNULL)
    try:
        deadline = perf_counter() + 10
        while True:
            if proc.poll() is not None or perf_counter() > deadline:
                raise RuntimeError("Filegnos did not start")
            try:
                request({"jsonrpc": "2.0", "id": 1, "method": "capabilities"})
                break
            except (FileNotFoundError, PermissionError, ConnectionRefusedError):
                pass  # The server binds, chmods the private socket, then listens.
            sleep(0.001)
        yield
    finally:
        proc.send_signal(signal.SIGINT)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def check_enrichment(expected):
    """Verify parser results outside the timed queries, regardless of queue order."""
    from filegnos.ipc import request

    for path in expected:
        if path.name == "bad.gguf":
            continue
        path = path.resolve(strict=True)  # Hugging Face snapshots point to blobs.
        if path.is_dir():
            path = path / "config.json"
        node = request({"jsonrpc": "2.0", "id": 1, "method": "get", "params": {"path": str(path)}})["result"]
        parser = "json" if path.name == "config.json" else "gguf"
        if node["semantic_status"] != "ready" or node["details"]["metadata"].get("parser") != parser:
            raise RuntimeError(f"Filegnos did not enrich {path}")


def trial(home, args, order, reference, baseline_scan):
    root = args.existing_root or home / "models"
    expected = reference if args.existing_root else fixture(root, args.groups, args.noise, args.files_per_dir)
    scan = [*CLI, "scan", str(root), "--enrich"]
    limit = (1000 if args.existing_root else PRIORITY_FILES * args.groups) if args.enrich else 0
    times, scores = {}, {}

    def query(backend, stage):
        start = perf_counter()
        if backend == "internal":
            rows = baseline_scan([root])
        else:
            client = Filegnos()
            rows = model_inventory.scan([root], filegnos=client)
        elapsed = perf_counter() - start
        if args.existing_root and not expected:
            if backend != "internal" or not rows:
                raise RuntimeError("The reference scan must find at least one model")
            expected.update(observations(rows))
        result = score(rows, expected)
        if backend == "filegnos":
            report = client.report()
            result["metadata_reused"] = report["metadata_reused"]
            if report["indexed_roots"] != [str(root)]:
                raise RuntimeError(f"Expected an indexed query, got {report}")
        previous = scores.setdefault(stage, {}).setdefault(backend, result)
        if previous != result:
            raise RuntimeError(f"Inconsistent {backend} results at {stage}")
        return elapsed

    def observe(stage):
        # Extra untimed calls count client-side operations only. The server
        # runs in another process with background enrichment disabled.
        for name in order:
            with patch("os.scandir", wraps=os.scandir) as listing, \
                    patch.object(Path, "open", autospec=True, side_effect=Path.open) as opened:
                query(name, stage)
            files = [call.args[0].name.lower() for call in opened.call_args_list
                     if call.args[0].is_relative_to(root)]
            scores[stage][name].update(directory_listings=listing.call_count, opens={
                "gguf": sum(f.endswith(".gguf") for f in files),
                "config": files.count("config.json"),
                "weight_index": sum(f.endswith(".safetensors.index.json") for f in files),
            })

    # In half the trials even the Filegnos state directory is absent when
    # SMoA first runs. The other half give Filegnos first use of the tree.
    times["cold"] = {}
    if order[0] == "internal":
        times["cold"]["internal"] = query("internal", "cold")
    start = perf_counter()
    subprocess.run([*scan, str(limit)], check=True, stdout=subprocess.DEVNULL)
    times["index"] = perf_counter() - start
    start = perf_counter()
    with server():
        times["startup"] = perf_counter() - start
        times["cold"]["filegnos"] = times["index"] + times["startup"] + query("filegnos", "cold")
        if order[0] == "filegnos":
            times["cold"]["internal"] = query("internal", "cold")
        warm = {name: [] for name in order}
        for i in range(args.repeats):
            for name in (order if i % 2 else order[::-1]):
                warm[name].append(query(name, "warm"))
        times["warm"] = {name: median(warm[name]) for name in order}
        observe("warm")
        if args.existing_root:
            return times, scores
        if args.enrich:
            check_enrichment(expected)
        added = root / "incoming/new/item.gguf"
        added.parent.mkdir()
        added.write_bytes(GGUF)
        expected[added] = GOOD
        for name in order:
            query(name, "before_refresh")
        times["changed"] = {}
        for name in order:
            if name == "filegnos":
                start = perf_counter()
                subprocess.run([*scan, "1" if args.enrich else "0", "--changed", str(added.parent)],
                               check=True, stdout=subprocess.DEVNULL)
                times["refresh"] = perf_counter() - start
            times["changed"][name] = query(name, "changed")
        times["changed"]["filegnos"] += times["refresh"]
        times["workload"] = {name: times["cold"][name] + sum(warm[name]) + times["changed"][name]
                             for name in order}
        observe("changed")
        if args.enrich:
            check_enrichment([added])
    return times, scores


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--baseline", type=Path, required=True, metavar="DIR",
                        help="Directory containing the historical model_inventory.py from dab9fbd")
    parser.add_argument("--trials", type=int, default=6)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--groups", type=int, default=4, help="Seven expected model records per group")
    parser.add_argument("--noise", type=int, default=2000, help="Additional unrelated files")
    parser.add_argument("--files-per-dir", type=int, default=50, help="Unrelated files per directory")
    parser.add_argument("--enrich", action="store_true", help="Include Filegnos header and config analysis")
    parser.add_argument("--existing-root", type=Path, help="Read an existing model directory without a change test. "
                        "With --enrich, Filegnos analyzes up to 1,000 files in the temporary index.")
    args = parser.parse_args()
    try:
        baseline_scan = load_baseline(args.baseline)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    if args.existing_root:
        root = args.existing_root.expanduser().resolve()
        if not root.is_dir() or Path.home().resolve().is_relative_to(root):
            parser.error("Choose a model directory, excluding home and its ancestors")
        args.existing_root = root
    if min(args.trials, args.repeats, args.groups, args.files_per_dir) < 1 or args.noise < 0:
        parser.error("Use positive counts (noise can be zero)")
    if args.enrich and PRIORITY_FILES * args.groups > 100_000:
        parser.error("Filegnos accepts at most 100,000 files per enrichment batch")
    samples, previous, reference = [], None, {}
    backends = ("internal", "filegnos")
    for i in range(args.trials):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"HOME": str(Path(tmp).resolve())}):
            # Start existing trees with the historical scanner that supplies the reference.
            first_pair = backends if args.existing_root else backends[::-1]
            order = first_pair if i % 2 == 0 else first_pair[::-1]
            times, scores = trial(Path.home(), args, order, reference, baseline_scan)
            if previous is not None and scores != previous:
                raise RuntimeError("Inconsistent inventory results across trials")
            samples.append(times)
            previous = scores
    summary, runs = {}, []
    stages = ("cold", "warm") if args.existing_root else ("cold", "warm", "changed", "workload")
    for stage in stages:
        ms = {name: 1000 * median(t[stage][name] for t in samples) for name in backends}
        summary[stage] = {**{k: round(v, 3) for k, v in ms.items()},
                          "filegnos_saving_pct": round(100 * (1 - ms["filegnos"] / ms["internal"]), 1)}
    for t in samples:
        runs.append({"first": next(iter(t["cold"])),
                     **{stage: {name: round(1000 * t[stage][name], 3) for name in backends}
                        for stage in stages}})
    details = {k: round(1000 * median(t[k] for t in samples), 3)
               for k in ("index", "startup", "refresh") if k in samples[0]}
    params = {k: v for k, v in vars(args).items() if k not in ("existing_root", "baseline")}
    if args.existing_root:
        params = dict(existing_root=True, trials=args.trials, repeats=args.repeats, enrich=args.enrich)
    params["baseline"] = "dab9fbd"
    print(json.dumps({"parameters": params, "python": platform.python_version(), "os": platform.system(),
                      "median_ms": summary, "filegnos_median_ms": details, "scores": scores,
                      "trials_ms": runs}, indent=2))


if __name__ == "__main__":
    main()
