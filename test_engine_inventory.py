"""Engine discovery uses indexed, current files and never runs a candidate."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import engine_inventory


class Index:
    def __init__(self):
        self.nodes = []
        self.queries = []
        self.checked = []

    def search(self, query="", *, category=None):
        self.queries.append((query, category))
        for path, node in self.nodes:
            if category == node["category"] and query in str(path).lower():
                yield path, node

    def current_file(self, path, node):
        self.checked.append(path)
        return path.is_file() and node["size"] == path.stat().st_size


class EngineInventoryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.index = Index()

    def add(self, name, category="program_candidate"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\nexit 83\n")
        path.chmod(0o700)
        self.index.nodes.append((path, {"kind": "file", "category": category,
                                        "size": path.stat().st_size}))
        return path

    def test_indexed_candidates_include_both_program_categories_and_exact_roles(self):
        for name in ("ds4-server", "ds4-agent", "ds4", "unsloth", "omlx-cli"):
            self.add("AI tools/" + name)
        self.add("client/opencode", "program")
        for name in ("ollama", "llama-cli", "llama-server", "vllm", "mlx_lm", "mlx_lm.server"):
            self.add("engines/" + name, "inference_engine_candidate")
        self.index.nodes.append(self.index.nodes[0])
        with patch.object(engine_inventory, "_WINDOWS", False), \
                patch("os.scandir", side_effect=AssertionError), \
                patch("subprocess.Popen", side_effect=AssertionError), \
                patch.object(Path, "open", side_effect=AssertionError):
            rows = engine_inventory.scan(self.index)
        self.assertEqual(len(rows), 12)
        self.assertEqual(len(self.index.checked), 12)
        self.assertTrue(all(row["source"] == "filegnos" for row in rows))
        by_name = {Path(row["path"]).name: row for row in rows}
        self.assertEqual({name for name, row in by_name.items() if row["selectable"]},
                         {"ds4-server", "opencode", "unsloth", "omlx-cli"})
        self.assertEqual(by_name["opencode"]["role"], "client")
        self.assertEqual(by_name["ds4-agent"]["engine"], "dwarfstar")
        self.assertEqual(by_name["ds4"]["role"], "cli")
        self.assertEqual(by_name["llama-cli"]["engine"], "llama.cpp")
        self.assertEqual(by_name["llama-server"]["role"], "server")
        self.assertTrue(all(category for _, category in self.index.queries))

    def test_scope_and_names_are_checked_before_touching_files(self):
        selected = self.add("tools/ds4-server")
        self.add("tools-old/ds4-server")
        self.add("tools/unsloth/other-command")
        self.add("tools/unsloth.py")
        self.add("tools/ds4-server.old")
        self.add("tools/ollama.sh", "inference_engine_candidate")
        self.index.nodes.append((self.root / "tools/opencode", {"kind": "directory",
                                                                 "category": "program"}))
        self.assertEqual(engine_inventory.scan(self.index, roots=[]), [])
        self.assertEqual(self.index.queries, [])
        with patch("engine_inventory._unlinked", return_value=True) as inspect:
            row, = engine_inventory.scan(self.index, roots=[self.root / "tools"])
        self.assertEqual(row["path"], str(selected))
        inspect.assert_called_once_with(selected)
        self.assertEqual(self.index.checked, [selected])

    def test_missing_replaced_and_nonexecutable_candidates(self):
        self.add("deleted/opencode").unlink()
        self.add("changed/unsloth").write_text("different")
        blocked = self.add("unusable/ds4-server")
        with patch("engine_inventory.os.access", return_value=False):
            row, = engine_inventory.scan(self.index)
        self.assertEqual(row["path"], str(blocked))
        self.assertFalse(row["executable"])
        self.assertFalse(row["selectable"])

    @unittest.skipUnless(os.name == "posix", "Creating symlinks may require Windows privileges")
    def test_replaced_link_or_ancestor_is_not_followed(self):
        command = self.add("allowed/bin/unsloth")
        command.parent.rename(self.root / "elsewhere")
        command.parent.symlink_to(self.root / "elsewhere", target_is_directory=True)
        link = self.add("allowed/opencode")
        link.unlink()
        link.symlink_to(self.root / "elsewhere/unsloth")
        self.assertEqual(engine_inventory.scan(self.index, roots=[self.root / "allowed"]), [])
        self.assertEqual(self.index.checked, [])

    def test_omlx_bundle_gui_is_distinct_from_the_server(self):
        self.add("oMLX.app/Contents/MacOS/oMLX", "inference_engine_candidate")
        self.add("oMLX.app/Contents/MacOS/omlx-cli")
        with patch.object(engine_inventory, "_WINDOWS", False):
            rows = engine_inventory.scan(self.index)
        self.assertEqual({row["role"]: row["selectable"] for row in rows},
                         {"gui": False, "server": True})

    def test_windows_suffixes_and_shell_wrappers(self):
        self.add("Program Files/DS4-Server.EXE", "program")
        self.add("tools/OPENCODE.cmd")
        self.add("tools/unsloth.bat")
        self.add("tools/unsloth")
        self.add("tools/opencode.exe.old")
        with patch.object(engine_inventory, "_WINDOWS", True):
            rows = engine_inventory.scan(self.index)
        by_name = {Path(row["path"]).name: row for row in rows}
        self.assertEqual(len(by_name), 4)
        self.assertEqual([name for name, row in by_name.items() if row["selectable"]],
                         ["DS4-Server.EXE"])
        self.assertTrue(by_name["OPENCODE.cmd"]["executable"])
        self.assertFalse(by_name["unsloth"]["executable"])
