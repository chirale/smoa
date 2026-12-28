"""Model discovery uses only the required Filegnos service within authorized roots."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import discovery
import discovery_summary
from filegnos_inventory import Filegnos, FilegnosError, IndexCoverageError
import installer
import model_inventory
from test.test_model_inventory import GGUF


class FilegnosTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home)}))
        self.root = self.home / "models"
        self.root.mkdir()
        self.folder = self.root / "weights"
        self.folder.mkdir()
        self.first = self.folder / "pair-1-of-2.gguf"
        self.first.write_bytes(GGUF)
        self.paths = [self.first]
        info = self.root.stat()
        self.node = dict(path=str(self.root), kind="directory", root=str(self.home),
                         coverage_complete=True, dev=str(info.st_dev), ino=str(info.st_ino),
                         mtime_ns=info.st_mtime_ns, ctime_ns=info.st_ctime_ns)
        self.owner = dict(path=str(self.home), generation=1, complete=True, scanned_ns=123,
                          exclusions={"paths": [], "mount_paths": []})
        self.client = Filegnos(self.request)

    def request(self, message):
        method, params = message["method"], message["params"]
        if method == "capabilities":
            result = {"api_version": 1}
        elif method == "status":
            result = {"roots": [self.owner.copy()]}
        elif method == "get":
            result = self.node if params["path"] == str(self.root) else None
        else:
            self.assertEqual(method, "search")
            paths = [p for p in self.paths if params["query"] in str(p).lower()]
            start = params["offset"]
            result = [{"path": str(p), "kind": "file"} for p in paths[start:start + params["limit"]]]
        return {"jsonrpc": "2.0", "id": message["id"], "result": result}

    def scan(self):
        return model_inventory.scan([self.root], filegnos=self.client)

    def test_selected_file_never_authorizes_parent_search(self):
        selected = self.home / "one.gguf"
        selected.write_bytes(GGUF)
        request = Mock(side_effect=self.request)
        client = Filegnos(request)
        row, = model_inventory.scan([selected, self.home], filegnos=client)
        self.assertEqual(row["path"], str(selected))
        self.assertEqual([call.args[0]["method"] for call in request.call_args_list], ["capabilities", "get"])
        self.assertEqual(request.call_args.args[0]["params"], {"path": str(selected)})

    def test_only_indexed_weights_are_candidates_and_deleted_shards_are_detected(self):
        second = self.folder / "pair-2-of-2.gguf"
        second.write_bytes(GGUF)
        with patch("model_inventory.os.walk", side_effect=AssertionError):
            self.assertFalse(self.scan()[0]["complete"])
            self.paths.append(second)
            self.assertTrue(self.scan()[0]["complete"])
            self.first.unlink()
            row, = self.scan()
            self.assertEqual(row["path"], str(second))
            self.assertFalse(row["complete"])
            second.unlink()
            self.assertEqual(self.scan(), [])

    def test_ignored_subtrees_and_replaced_ancestor_are_not_listed(self):
        elsewhere = self.home / "private"
        elsewhere.mkdir()
        (elsewhere / "hidden.gguf").write_bytes(GGUF)
        (self.folder / "escape").symlink_to(elsewhere, target_is_directory=True)
        for directory in ("blobs", "datasets--demo", "spaces--test", ".git", "escape"):
            self.paths.append(self.folder / directory / "hidden.gguf")
        self.paths.append(elsewhere / "hidden.gguf")
        with patch("model_inventory.os.scandir", side_effect=AssertionError):
            row, = self.scan()
        self.assertEqual(row["path"], str(self.first))
        self.assertNotIn("private", json.dumps(self.client.report()))

    def test_unusable_roots_stop_instead_of_scanning(self):
        for node, reason in [(None, "not_indexed"), (dict(self.node, ino="0"), "stale"),
                             (dict(self.node, coverage_complete=False), "incomplete")]:
            with self.subTest(reason=reason), patch.object(self, "node", node):
                with patch("os.walk", side_effect=AssertionError), self.assertRaisesRegex(IndexCoverageError, reason):
                    self.scan()

    def test_root_swapped_for_link_during_rpc_is_rejected(self):
        elsewhere = self.home / "other"
        elsewhere.mkdir()
        (elsewhere / "outside.gguf").write_bytes(GGUF)

        def replaced(message):
            if message["method"] == "get":
                self.root.rename(self.home / "old")
                self.root.symlink_to(elsewhere, target_is_directory=True)
            return self.request(message)

        self.client = Filegnos(replaced)
        with patch("os.walk", side_effect=AssertionError), self.assertRaisesRegex(IndexCoverageError, "stale"):
            self.scan()

    def test_changed_generation_discards_results(self):
        def changed(message):
            if message["method"] == "search":
                self.owner["generation"] += 1
            return self.request(message)

        self.paths.clear()
        self.client = Filegnos(changed)
        with self.assertRaisesRegex(IndexCoverageError, "changed"):
            self.scan()

    def test_smaller_pages_retry_same_offset(self):
        self.paths = [self.folder / f"{i}.gguf" for i in range(32)] + [self.first]
        offsets = []

        def limited(message):
            if message["method"] == "search" and message["params"]["query"] == ".gguf":
                params = message["params"]
                offsets.append((params["offset"], params["limit"]))
                if params["limit"] > 16:
                    return {"jsonrpc": "2.0", "id": 1, "error": {"code": -32001}}
            return self.request(message)

        self.client = Filegnos(limited)
        self.assertEqual(len(self.scan()), 1)
        self.assertEqual(offsets, [(0, 32), (0, 16), (16, 16), (32, 16)])

    def test_adjacent_gguf_must_be_indexed_and_directly_beside_server(self):
        weight = self.root / "direct-1-of-2.gguf"
        weight.write_bytes(GGUF)
        (self.root / "direct-2-of-2.gguf").write_bytes(GGUF)
        self.paths.append(weight)
        with patch("os.scandir", side_effect=AssertionError):
            row, = model_inventory.scan([], adjacent={self.root}, filegnos=self.client)
        self.assertEqual(row["path"], str(weight))
        self.assertFalse(row["complete"])

    def test_deleted_safetensors_map_cannot_make_a_variant_look_complete(self):
        (self.folder / "config.json").write_text("{}")
        tensor = self.folder / "model.safetensors"
        tensor.write_bytes(b"fixture")
        self.paths = [tensor, self.folder / "model.safetensors.index.json"]
        row, = self.scan()
        self.assertFalse(row["complete"])

    def test_unavailable_service_blocks_empty_inventory_and_late_metadata_reads(self):
        offline = Filegnos(Mock(side_effect=TimeoutError()))
        with self.assertRaises(FilegnosError):
            model_inventory.scan([], filegnos=offline)

        def disconnected(message):
            if message["method"] == "get":
                raise ConnectionResetError()
            return self.request(message)

        with patch("model_inventory._gguf_metadata", side_effect=AssertionError), self.assertRaises(FilegnosError):
            model_inventory.scan([self.first], filegnos=Filegnos(disconnected))

    def test_metadata_requires_header_evidence_and_current_identity(self):
        info = self.first.stat()
        data = {"parser": "gguf", "gguf_version": 3, "parser_status": "complete",
                "architecture": "indexed", "quantization_code": 15}
        node = dict(path=str(self.first), kind="file", format="gguf", semantic_status="ready",
                    dev=str(info.st_dev), ino=str(info.st_ino), size=info.st_size,
                    mtime_ns=info.st_mtime_ns, ctime_ns=info.st_ctime_ns,
                    details={"metadata": data, "evidence": ["magic:GGUF"]})

        def exact_get(message):
            self.assertEqual(message["method"], "get")
            return {"jsonrpc": "2.0", "id": 1, "result": node}

        client = Filegnos(exact_get)
        with patch.object(Path, "open", side_effect=AssertionError):
            self.assertEqual(client.metadata(self.first, "gguf")["architecture"], "indexed")
        for change in ({"semantic_status": "pending"}, {"semantic_status": "stale"},
                       {"semantic_status": "error"}, {"semantic_status": "skipped"},
                       {"ctime_ns": 0}, {"size": 0}, {"ino": "0"}, {"kind": "symlink"},
                       {"details": {"metadata": data, "evidence": []}}):
            with self.subTest(change=change), patch.dict(node, change):
                self.assertIsNone(client.metadata(self.first, "gguf"))

    def test_invalid_or_unavailable_service_cannot_report_success(self):
        with patch.dict(sys.modules, {"filegnos.ipc": None}), self.assertRaisesRegex(FilegnosError, "cannot import"):
            Filegnos()
        for request in [Mock(side_effect=TimeoutError()), Mock(return_value={}),
                        Mock(return_value={"jsonrpc": "2.0", "id": 1, "error": {"message": "secret"}})]:
            with self.subTest(request=request), self.assertRaisesRegex(FilegnosError, "Filegnos") as error:
                Filegnos(request).folders([self.root])
            self.assertNotIn("secret", str(error.exception))
        self.paths.append(self.root / "../private/demo.gguf")
        with self.assertRaisesRegex(FilegnosError, "Invalid Filegnos path"):
            self.scan()

    def test_required_by_default_and_summary(self):
        parser = argparse.ArgumentParser()
        modes = parser.add_subparsers()
        discovery.add_command(modes)
        installer.add_command(modes)
        for mode in ("discover", "install"):
            self.assertFalse(hasattr(parser.parse_args([mode]), "filegnos"))
        self.scan()
        summary = discovery_summary.summarize({}, {"filegnos": self.client.report()})
        self.assertEqual(summary["filegnos"]["indexed_roots"], 1)
        self.assertNotIn("fallback_roots", summary["filegnos"])
        self.assertEqual(summary["filegnos"]["metadata_reused"], 0)
        self.assertIn("rescan", summary["filegnos"]["freshness"])
        self.assertNotIn(str(self.root), json.dumps(summary))


if __name__ == "__main__":
    unittest.main()
