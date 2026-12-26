"""PATH inventory finds arbitrary commands without executing or reading them."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import path_inventory


@unittest.skipIf(os.name == "nt", "POSIX PATH permissions and symlinks required")
class PathInventoryTest(unittest.TestCase):
    def setUp(self):
        tree = tempfile.TemporaryDirectory()
        self.addCleanup(tree.cleanup)
        self.home = Path(tree.name).resolve()
        self.first = self.home / "first bin"
        self.second = self.home / "second 'quoted' bin"
        self.first.mkdir()
        self.second.mkdir()
        env = patch.dict(os.environ, {"PATH": os.pathsep.join(map(str, (self.first, self.second)))})
        env.start()
        self.addCleanup(env.stop)

    def executable(self, directory, name):
        path = directory / name
        path.write_text("#!/an/interpreter/that/does/not/exist\nsecret command body\n")
        path.chmod(0o700)
        return path

    def rows(self, result, name):
        return [row for row in result["commands"] if row["name"] == name]

    def test_unknown_command_is_found_without_reading_bodies_or_executing_anything(self):
        splash = self.executable(self.second, "splash")
        data_file = self.first / "data.json"
        data_file.write_text('{"secret":"not a command"}')
        data_file.chmod(0o600)
        with ExitStack() as stack:
            for name in ("subprocess.Popen", "subprocess.run", "builtins.open", "pathlib.Path.open"):
                stack.enter_context(patch(name, side_effect=AssertionError("Unexpected execution/read")))
            result = path_inventory.scan(self.home)
        self.assertEqual(len(result["commands"]), 1)
        row = result["commands"][0]
        self.assertEqual(row["name"], "splash")
        self.assertEqual(row["path"], str(splash))
        self.assertEqual(row["path_index"], 1)
        self.assertTrue(row["under_home"])
        self.assertTrue(row["executable"])
        self.assertTrue(row["effective"])
        self.assertEqual(row["status"], "available")
        self.assertNotIn("engine", row)
        self.assertFalse(result["runtime_verified"])
        self.assertNotIn("secret", json.dumps(result))
        self.assertNotIn("interpreter", json.dumps(result))

    def test_path_order_marks_shadowed_executables_and_has_stable_output_order(self):
        first = self.executable(self.first, "splash")
        self.executable(self.first, "z-last")
        self.executable(self.first, "a-first")
        second = self.executable(self.second, "splash")
        result = path_inventory.scan(self.home)
        rows = self.rows(result, "splash")
        self.assertEqual([row["path"] for row in rows], [str(first), str(second)])
        self.assertEqual([row["effective"] for row in rows], [True, False])
        self.assertEqual(rows[1]["shadowed_by"], str(first))
        self.assertEqual(result["commands"], sorted(result["commands"], key=lambda row: (row["path_index"], row["name"])))
        self.assertEqual(result, path_inventory.scan(self.home))

    def test_broken_and_nonexecutable_entries_never_shadow_a_working_later_command(self):
        missing_target = self.home / "Volumes/Unmounted/oMLX"
        (self.first / "omlx").symlink_to(missing_target)
        blocked = self.executable(self.first, "splash")
        blocked.chmod(0o600)
        for name in ("omlx", "splash"):
            self.executable(self.second, name)
        result = path_inventory.scan(self.home, names=("omlx", "splash"))
        for name, status in (("omlx", "missing_target"), ("splash", "not_executable")):
            rows = self.rows(result, name)
            self.assertEqual(rows[0]["status"], status)
            self.assertFalse(rows[0]["effective"])
            self.assertFalse(rows[0]["executable"])
            self.assertTrue(rows[1]["effective"])
            self.assertIsNone(rows[1]["shadowed_by"])
        broken = self.rows(result, "omlx")[0]
        self.assertEqual(broken["kind"], "symlink")
        self.assertEqual(broken["resolved_target"], str(missing_target))
        self.assertEqual(broken["link_target"], str(missing_target))
        self.assertEqual(result["unavailable_requested"], [])

    def test_symlink_targets_are_resolved_without_treating_directories_as_commands(self):
        target = self.executable(self.home, "real launcher")
        (self.first / "splash").symlink_to("../real launcher")
        (self.first / "folder-link").symlink_to(self.home)
        (self.first / "dangling").symlink_to("../missing")
        (self.first / "loop").symlink_to("loop")
        result = path_inventory.scan(self.home)
        link = self.rows(result, "splash")[0]
        self.assertEqual(link["resolved_target"], str(target))
        self.assertEqual(link["link_target"], "../real launcher")
        self.assertTrue(link["effective"])
        self.assertEqual(self.rows(result, "folder-link")[0]["status"], "not_regular")
        self.assertFalse(self.rows(result, "folder-link")[0]["effective"])
        self.assertEqual(self.rows(result, "dangling")[0]["status"], "missing_target")
        self.assertEqual(self.rows(result, "loop")[0]["status"], "link_loop")

    def test_exact_requested_names_bypass_both_enumeration_limits(self):
        self.executable(self.first, "filler")
        splash = self.executable(self.second, "splash")
        for entry_limit, command_limit in ((0, 0), (1, 1)):
            with self.subTest(entries=entry_limit, commands=command_limit):
                result = path_inventory.scan(self.home, names=("splash", "absent"),
                                             max_entries=entry_limit, max_commands=command_limit)
                row = self.rows(result, "splash")[0]
                self.assertEqual(row["path"], str(splash))
                self.assertTrue(row["requested"])
                self.assertTrue(row["effective"])
                self.assertTrue(result["truncated"])
                self.assertEqual(result["named_lookups"], 4)
                self.assertLessEqual(result["entries_examined"], entry_limit)
                self.assertEqual(result["unavailable_requested"], ["absent"])
                self.assertEqual(self.rows(result, "absent"), [])

    def test_explicit_captured_path_precedes_the_current_process_path(self):
        captured = self.executable(self.first, "splash")
        self.executable(self.second, "splash")
        with patch.dict(os.environ, {"PATH": str(self.second)}):
            result = path_inventory.scan(self.home, names=("splash",), path_entries=(self.first, self.second))
        self.assertEqual(result["path_source"], "provided")
        self.assertEqual(self.rows(result, "splash")[0]["path"], str(captured))
        self.assertTrue(self.rows(result, "splash")[0]["effective"])
        self.assertFalse(self.rows(result, "splash")[1]["effective"])

    def test_duplicate_directories_do_not_spend_the_enumeration_budget_twice(self):
        self.executable(self.first, "splash")
        self.executable(self.second, "other-command")
        result = path_inventory.scan(self.home, path_entries=(self.first, self.first, self.second),
                                     max_entries=2, max_commands=2)
        self.assertEqual([row["name"] for row in result["commands"]], ["splash", "other-command"])
        self.assertEqual(result["entries_examined"], 2)
        self.assertEqual(result["directories"][1]["status"], "duplicate")
        self.assertEqual(result["directories"][1]["duplicate_of"], 0)
        self.assertEqual(result["commands"][1]["path_index"], 2)

    def test_empty_and_relative_path_entries_follow_the_current_directory(self):
        original = Path.cwd()
        self.addCleanup(os.chdir, original)
        os.chdir(self.home)
        local = self.executable(self.home, "current-command")
        nested = self.executable(self.first, "name with 'quotes'")
        with patch.dict(os.environ, {"PATH": os.pathsep.join(("", "first bin"))}):
            result = path_inventory.scan(self.home, names=("name with 'quotes'",))
        self.assertEqual(self.rows(result, "current-command")[0]["path"], str(local))
        self.assertEqual(self.rows(result, "name with 'quotes'")[0]["path"], str(nested))
        self.assertEqual(result["directories"][0]["path"], str(self.home))
        self.assertEqual(result["directories"][1]["path"], str(self.first))

    def test_unavailable_directories_are_reported_without_fake_command_rows(self):
        data_file = self.home / "not-a-directory"
        data_file.write_text("data")
        missing = self.home / "missing"
        result = path_inventory.scan(self.home, names=("splash",), path_entries=(missing, data_file))
        self.assertEqual([row["status"] for row in result["directories"]], ["missing", "not_directory"])
        self.assertEqual(result["commands"], [])
        self.assertEqual(result["unavailable_requested"], ["splash"])
        self.assertEqual(result["named_lookups"], 2)

    def test_unset_path_does_not_invent_current_directory_or_default_shell_paths(self):
        with patch.dict(os.environ, {}, clear=True):
            result = path_inventory.scan(self.home, names=("splash",))
        self.assertFalse(result["path_present"])
        self.assertEqual(result["directories"], [])
        self.assertEqual(result["commands"], [])
        self.assertEqual(result["unavailable_requested"], ["splash"])


class CommandNamesTest(unittest.TestCase):
    def test_invalid_names_are_rejected_before_filesystem_inspection(self):
        for name in ("", ".", "..", "dir/splash", "dir\\splash", "bad\0name", "bad\nname", "bad\u202ename", None):
            with self.subTest(name=name), \
                    patch("pathlib.Path.cwd", side_effect=AssertionError("Filesystem touched")), \
                    self.assertRaisesRegex(ValueError, "command name"):
                path_inventory.scan(Path("/unused"), names=(name,))

    def test_literal_names_are_deduplicated_without_shell_parsing(self):
        self.assertEqual(path_inventory.command_names(["splash", "quoted 'name'", "splash"]),
                         ("quoted 'name'", "splash"))
        self.assertEqual(path_inventory.command_names("splash"), ("splash",))


if __name__ == "__main__":
    unittest.main()
