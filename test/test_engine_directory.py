"""Explicit engine roots stay bounded, static and independent of home inventory."""
import argparse
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import discovery
import executable_inventory
import installer
from test import test_discovery


class EngineDirectoryTest(unittest.TestCase):
    def setUp(self):
        self.fixture = test_discovery.DiscoveryTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        (self.fixture.home / "bin/ds4-server").unlink()
        self.outside = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def executable(self, root, name="ds4-server", *, executable=True):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\nexit 91\n")
        path.chmod(0o700 if executable else 0o600)
        return path

    def test_discover_and_install_accept_repeatable_engine_directories(self):
        parser = argparse.ArgumentParser()
        modes = parser.add_subparsers()
        discovery.add_command(modes)
        installer.add_command(modes)
        for mode in ("discover", "install"):
            args = parser.parse_args([mode, "--engine-dir", "first", "--engine-dir", "second dir"])
            self.assertEqual(args.engine_dir, [Path("first"), Path("second dir")])

    def test_default_home_finds_ai_checkout_and_adjacent_weights(self):
        root = self.fixture.home / "AI/ds4-nano-best"
        server = self.executable(root)
        weights = root / "gguf/Mistral-5-Nano-smallest.gguf"
        weights.parent.mkdir()
        weights.write_bytes(b"GGUF" + bytes(256))
        with patch("history_hints.collect", side_effect=AssertionError("No history authorization")):
            report = json.loads(self.fixture.launch("--no-history", "--inventory-only"))
        self.assertEqual(report["binaries"]["dwarfstar"], str(server))
        self.assertEqual(report["profiles"]["D_M5N"]["selected"], str(weights))
        self.assertEqual(report["executable_search"]["dwarfstar"]["roots"][0]["path"], str(self.fixture.home))

    def test_guided_setup_skips_recursive_home_fallback_when_the_index_has_no_server(self):
        self.executable(self.fixture.home / "unindexed")
        with patch("executable_inventory.scan_dwarfstar", side_effect=AssertionError("Unexpected home search")):
            report = json.loads(self.fixture.launch("--no-history", "--inventory-only", "--no-home-search"))
        self.assertIsNone(report["binaries"]["dwarfstar"])
        self.assertNotIn("dwarfstar", report["executable_search"])

    def test_explicit_external_root_replaces_home_search_and_finds_weights(self):
        root = self.outside / "Arbitrary engine directory"
        server = self.executable(root / "nested checkout")
        weights = server.parent / "gguf/Mistral-5-Nano-smallest.gguf"
        weights.parent.mkdir()
        weights.write_bytes(b"GGUF" + bytes(256))
        scan = executable_inventory.scan_dwarfstar
        with patch("executable_inventory.scan_dwarfstar", wraps=scan) as observed, \
                patch("subprocess.Popen", side_effect=AssertionError("No command execution")), \
                patch("os.system", side_effect=AssertionError("No command execution")):
            report = json.loads(self.fixture.launch(
                "--no-history", "--inventory-only", "--engine-dir", root))
        self.assertEqual(report["binaries"]["dwarfstar"], str(server))
        self.assertEqual(report["profiles"]["D_M5N"]["selected"], str(weights))
        self.assertEqual([call.args[0] for call in observed.call_args_list], [root])
        inventory = report["executable_search"]["dwarfstar"]
        self.assertEqual(inventory["roots"], [{"path": str(root), "resolved_path": str(root)}])
        self.assertFalse(inventory["truncated"])
        self.assertGreater(inventory["counts"]["entries_seen"], 0)

    def test_explicit_root_alias_is_resolved_without_following_internal_links(self):
        root = self.outside / "engine"
        server = self.executable(root)
        elsewhere = self.outside / "elsewhere"
        self.executable(elsewhere)
        alias = self.fixture.home / "Engine alias"
        try:
            alias.symlink_to(root, target_is_directory=True)
            (root / "escape").symlink_to(elsewhere, target_is_directory=True)
            (root / "ds4-server-outside").symlink_to(elsewhere / "ds4-server")
        except OSError as exc:
            self.skipTest(f"Symlink creation unavailable: {exc}")
        selected, inventory = discovery.find_dwarfstar(self.fixture.home, [], engine_dirs=[alias])
        self.assertEqual(selected, str(server))
        self.assertEqual(inventory["candidates"], [str(server)])
        self.assertEqual(inventory["roots"], [{"path": str(alias), "resolved_path": str(root)}])

    def test_multiple_roots_and_incomplete_search_do_not_auto_select(self):
        first = self.executable(self.outside / "first")
        second = self.executable(self.outside / "second")
        roots = [first.parent, second.parent]
        selected, inventory = discovery.find_dwarfstar(self.fixture.home, [], engine_dirs=roots)
        self.assertIsNone(selected)
        self.assertEqual(inventory["candidates"], [str(first), str(second)])
        limited = executable_inventory.scan_dwarfstar_roots(roots, max_entries=1)
        self.assertEqual(limited["candidates"], [str(first)])
        self.assertTrue(limited["truncated"])
        self.assertIn("entry_limit", limited["truncation_reasons"])
        with patch("executable_inventory.scan_dwarfstar_roots", return_value=limited):
            self.assertIsNone(discovery.find_dwarfstar(self.fixture.home, [], engine_dirs=roots)[0])

    def test_aliases_of_same_explicit_root_do_not_create_ambiguity(self):
        root = self.outside / "engine"
        server = self.executable(root)
        alias = self.fixture.home / "alias"
        try:
            alias.symlink_to(root, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"Symlink creation unavailable: {exc}")
        selected, inventory = discovery.find_dwarfstar(self.fixture.home, [], engine_dirs=[alias, root])
        self.assertEqual(selected, str(server))
        self.assertEqual(len(inventory["roots"]), 1)

    @unittest.skipUnless(os.name == "posix", "Requires POSIX executable permission bits")
    def test_nonexecutable_server_and_helpers_are_not_selected(self):
        root = self.outside / "engine"
        server = self.executable(root, executable=False)
        helper = self.executable(root, "ds4-convert")
        cli = self.executable(root, "ds4")
        self.executable(root, "ds4.c")
        selected, inventory = discovery.find_dwarfstar(self.fixture.home, [], engine_dirs=[root])
        self.assertIsNone(selected)
        self.assertEqual(inventory["candidates"], sorted([str(helper), str(cli)]))
        self.assertEqual(inventory["not_executable"], [str(server)])

    def test_explicit_filesystem_root_is_not_scanned(self):
        root = Path(self.outside.anchor)
        with patch("executable_inventory.os.scandir", side_effect=AssertionError("No global scan")):
            inventory = executable_inventory.scan_dwarfstar_roots([root])
        self.assertTrue(inventory["truncated"])
        self.assertEqual(inventory["truncation_reasons"], ["filesystem_root"])


if __name__ == "__main__":
    unittest.main()
