"""Synthetic filesystem inventory; no executable or model is ever launched."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from executable_inventory import scan_dwarfstar


class ExecutableInventoryTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.home = self.root / "test home"
        self.home.mkdir()

    def executable(self, name, executable=True):
        path = self.home / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\nexit 91\n", encoding="utf-8")
        path.chmod(0o700 if executable else 0o600)
        return path

    def test_nested_executables_without_path_or_execution(self):
        expected = [self.executable(name) for name in (
            "Dwarf Star/ds4", "engines/old/ds4-server", "engines/new/ds4-metal",
            "custom/ds4-launch.sh",
        )]
        self.executable("other/server")
        self.executable("other/DS4-server")
        with patch.dict(os.environ, {"PATH": ""}), \
                patch("subprocess.Popen", side_effect=AssertionError("Unexpected execution")), \
                patch("os.system", side_effect=AssertionError("Unexpected execution")):
            result = scan_dwarfstar(self.home)
        self.assertEqual(result, {"candidates": sorted(map(str, expected)), "truncated": False})

    def test_sources_models_and_excluded_trees_are_not_candidates(self):
        for name in ("src/ds4.c", "src/ds4.h", "notes/ds4.md", "models/ds4.gguf",
                     "models/ds4.safetensors", "logs/ds4.log", "src/ds4.json",
                     ".cache/ds4", "project/.git/ds4", "project/.venv/ds4",
                     "project/node_modules/ds4", "Library/ds4", "cache/ds4",
                     "project/venv/ds4"):
            self.executable(name)
        self.assertEqual(scan_dwarfstar(self.home), {"candidates": [], "truncated": False})

    @unittest.skipUnless(os.name == "posix", "Requires POSIX executable permission bits")
    def test_nonexecutable_files_are_not_candidates(self):
        self.executable("engines/ds4", executable=False)
        self.assertEqual(scan_dwarfstar(self.home)["candidates"], [])

    def test_symlinks_stay_inside_home_and_directory_links_are_not_walked(self):
        real = self.executable("engine/server")
        outside = self.root / "outside"
        outside.mkdir()
        binary = outside / "ds4"
        binary.write_text("#!/bin/sh\nexit 91\n")
        binary.chmod(0o700)
        try:
            link = self.home / "ds4-local"
            link.symlink_to(real)
            (self.home / "ds4-outside").symlink_to(binary)
            (self.home / "linked-directory").symlink_to(outside, target_is_directory=True)
            (self.home / "ds4-dangling").symlink_to(self.home / "missing")
        except OSError as exc:
            self.skipTest(f"Symlink creation unavailable: {exc}")
        self.assertEqual(scan_dwarfstar(self.home), {"candidates": [str(link)], "truncated": False})

    def test_depth_limit_marks_search_as_incomplete(self):
        shallow = self.executable("first/ds4")
        deep = self.executable("first/second/ds4-server")
        result = scan_dwarfstar(self.home, max_depth=1)
        self.assertEqual(result, {"candidates": [str(shallow)], "truncated": True})
        self.assertEqual(scan_dwarfstar(self.home, max_depth=2),
                         {"candidates": sorted([str(shallow), str(deep)]), "truncated": False})

    def test_entry_budget_does_not_use_partial_directory_order(self):
        self.executable("ds4")
        self.executable("ds4-server")
        self.executable("other")
        self.assertEqual(scan_dwarfstar(self.home, max_entries=2),
                         {"candidates": [], "truncated": True})
        self.assertFalse(scan_dwarfstar(self.home, max_entries=3)["truncated"])

    def test_unreadable_directory_does_not_hide_other_candidates(self):
        blocked = self.home / "blocked"
        blocked.mkdir()
        found = self.executable("readable/ds4")
        scandir = os.scandir

        def guarded(path):
            if Path(path) == blocked:
                raise PermissionError("Synthetic unreadable directory")
            return scandir(path)

        with patch("executable_inventory.os.scandir", side_effect=guarded):
            self.assertEqual(scan_dwarfstar(self.home),
                             {"candidates": [str(found)], "truncated": True})

    def test_invalid_root_and_budget_inputs(self):
        self.assertEqual(scan_dwarfstar(self.home / "absent"), {"candidates": [], "truncated": True})
        file = self.executable("ordinary-file")
        self.assertEqual(scan_dwarfstar(file), {"candidates": [], "truncated": True})
        for options in ({"max_depth": -1}, {"max_depth": True}, {"max_entries": 0},
                        {"max_entries": False}, {"max_entries": 1.5}):
            with self.subTest(options=options), self.assertRaises(ValueError):
                scan_dwarfstar(self.home, **options)

    def test_detailed_inventory_explains_depth_and_entry_limits(self):
        self.executable("first/second/ds4-server")
        result = scan_dwarfstar(self.home, max_depth=0, detailed=True)
        self.assertEqual(result["truncation_reasons"], ["depth_limit"])
        self.assertEqual(result["truncation_details"], [
            {"reason": "depth_limit", "path": str(self.home / "first")}])
        self.assertEqual(result["counts"]["entries_seen"], 1)
        self.assertEqual(result["counts"]["directories_scanned"], 1)
        self.executable("other")
        result = scan_dwarfstar(self.home, max_entries=1, detailed=True)
        self.assertEqual(result["truncation_reasons"], ["entry_limit"])
        self.assertEqual(result["candidates"], [])
        self.assertEqual(result["limits"], {"max_depth": 6, "max_entries": 1})

    @unittest.skipUnless(os.name == "posix", "Requires POSIX executable permission bits")
    def test_detailed_nonexecutable_evidence_is_bounded(self):
        for index in range(25):
            self.executable(f"ds4-server-{index:02d}", executable=False)
        result = scan_dwarfstar(self.home, detailed=True)
        self.assertEqual(result["candidates"], [])
        self.assertFalse(result["truncated"])
        self.assertEqual(len(result["not_executable"]), 20)
        self.assertEqual(result["not_executable_omitted"], 5)
        self.assertEqual(result["counts"]["not_executable"], 25)

    def test_detailed_root_failure_retains_requested_path(self):
        absent = self.home / "absent"
        result = scan_dwarfstar(absent, detailed=True)
        self.assertEqual(result["roots"], [{"path": str(absent), "resolved_path": None}])
        self.assertEqual(result["truncation_reasons"], ["root_unavailable"])
        self.assertEqual(result["counts"]["entries_seen"], 0)


if __name__ == "__main__":
    unittest.main()
