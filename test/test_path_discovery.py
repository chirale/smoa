"""PATH evidence reaches discovery without executing commands or requiring routes."""
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import discovery_summary
from test import test_discovery


class PathDiscoveryTest(unittest.TestCase):
    def setUp(self):
        self.fixture = test_discovery.DiscoveryTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.home = self.fixture.home
        self.bin = self.home / "bin"
        self.enterContext(patch("omlx_installation._SYSTEM_APPLICATIONS", self.home / "Applications"))
        for name in ("history_hints.collect", "os.system", "builtins.input"):
            self.enterContext(patch(name, side_effect=AssertionError("Unexpected execution, history or interview")))

    def executable(self, path, body="#!/bin/sh\nexit 91\n"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
        path.chmod(0o700)
        return path

    def inventory(self, *args, summary=False):
        options = ["--inventory-only", "--no-history", *args]
        if summary:
            options.append("--summary")
        # The shared fixture also rejects subprocess and socket creation.
        output = self.fixture.launch(*options)
        return json.loads(output)

    @staticmethod
    def command(report, path, *, summary=False):
        rows = report["commands"] if summary else report["command_inventory"]["commands"]
        return next(row for row in rows if row["path"] == str(path))

    def mounted_shim(self, path):
        target = Path("/Volumes/SMoA-test-unmounted/oMLX.app/Contents/MacOS/omlx-cli")
        quoted = "'" + str(target).replace("'", "'\"'\"'") + "'"
        self.executable(path, f'#!/bin/sh\nexec {quoted} "$@"\n')
        return target

    def test_splash_is_found_without_a_provider_and_never_treated_as_an_engine(self):
        self.fixture.config.unlink()
        splash = self.executable(self.bin / "splash", "#!/bin/sh\n# private-script-marker\nexit 91\n")
        full = self.inventory()
        compact = self.inventory(summary=True)
        for report, summary in ((full, False), (compact, True)):
            row = self.command(report, splash, summary=summary)
            self.assertEqual(row["name"], "splash")
            self.assertEqual(row["status"], "available")
            self.assertNotIn("splash", report["binaries"])
            self.assertNotIn("private-script-marker", json.dumps(report))
        self.assertEqual(full["local_providers"], [])
        self.assertEqual(compact["routes"], [])
        self.assertFalse(full["command_inventory"]["runtime_verified"])
        self.assertEqual(full["history_mode"], "excluded")
        self.assertEqual(full["history_files"], 0)
        self.assertFalse(self.fixture.cfg.exists())
        self.assertFalse(self.fixture.report.exists())

    @unittest.skipUnless(os.name == "posix", "Requires POSIX /Volumes path semantics")
    def test_arbitrary_path_omlx_wrapper_retains_missing_mount_target_evidence(self):
        stale = self.bin / "omlx"
        target = self.mounted_shim(stale)
        full = self.inventory()
        compact = self.inventory(summary=True)
        self.assertIsNone(full["binaries"]["omlx"])
        # Shell resolution sees an executable wrapper; usability is a separate fact.
        self.assertTrue(self.command(full, stale)["executable"])
        self.assertIn("No usable oMLX CLI is available", json.dumps(full["profiles"]))
        for report in (full, compact):
            row = next(row for row in report["installations"]["omlx"] if row["command_path"] == str(stale))
            self.assertFalse(row["available"])
            self.assertEqual(row["reason"], "missing_mount_target")
            self.assertEqual(row["target_path"], str(target))
            self.assertEqual(row["mount_point"], "/Volumes/SMoA-test-unmounted")
            self.assertTrue(row["mounted_volume"])

    @unittest.skipUnless(os.name == "posix", "Requires POSIX /Volumes path semantics")
    def test_working_fallback_is_selected_without_hiding_broken_first_wrapper(self):
        stale = self.bin / "omlx"
        self.mounted_shim(stale)
        fallback = self.executable(self.home / "fallback bin/omlx")
        self.enterContext(patch.dict(os.environ, {"PATH": os.pathsep.join((str(self.bin), str(fallback.parent)))}))
        full = self.inventory()
        compact = self.inventory(summary=True)
        self.assertEqual(full["binaries"]["omlx"], str(fallback))
        self.assertEqual(compact["binaries"]["omlx"], str(fallback))
        self.assertTrue(self.command(full, stale)["effective"])
        self.assertFalse(self.command(full, fallback)["effective"])
        for report in (full, compact):
            entries = {row["command_path"]: row for row in report["installations"]["omlx"]}
            self.assertFalse(entries[str(stale)]["available"])
            self.assertEqual(entries[str(stale)]["reason"], "missing_mount_target")
            self.assertTrue(entries[str(fallback)]["available"])

    def test_captured_path_recovers_commands_and_takes_priority_over_harness_path(self):
        original = self.home / "original shell/venv/bin"
        splash = self.executable(original / "splash")
        engine = self.executable(original / "omlx")
        opencode = self.executable(original / "opencode")
        self.assertEqual(os.environ["PATH"], str(self.bin))
        full = self.inventory("--path-dir", str(original))
        compact = self.inventory("--path-dir", str(original), summary=True)
        for report, summary in ((full, False), (compact, True)):
            self.assertEqual(report["binaries"]["omlx"], str(engine))
            self.assertEqual(report["binaries"]["opencode"], str(opencode))
            self.assertEqual(self.command(report, splash, summary=summary)["status"], "available")
        self.assertEqual(full["command_inventory"]["directories"][0]["path"], str(original))
        self.assertEqual(os.environ["PATH"], str(self.bin))

    def test_summary_retains_requested_commands_and_counts_omitted_path_evidence(self):
        for number in range(discovery_summary.ITEM_LIMIT + 10):
            self.executable(self.bin / f"ordinary-{number:02d}")
        requested = self.executable(self.bin / "zz-user-command")
        splash = self.executable(self.bin / "splash")
        full = self.inventory("--command", requested.name)
        compact = self.inventory("--command", requested.name, summary=True)
        self.assertEqual(self.command(compact, requested, summary=True)["status"], "available")
        self.assertEqual(self.command(compact, splash, summary=True)["status"], "available")
        total = len(full["command_inventory"]["commands"])
        self.assertEqual(compact["totals"]["commands"], total)
        self.assertLessEqual(len(compact["commands"]), discovery_summary.ITEM_LIMIT)
        self.assertEqual(compact["omitted"]["commands"], total - len(compact["commands"]))
        self.assertIn("commands_truncated", compact)


if __name__ == "__main__":
    unittest.main()
