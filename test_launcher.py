"""Launcher flow with a fake SMoA executable; no downloads or inference.

Host/TTY guards are bypassed in the temporary test copy. Use zsh when available,
otherwise bash for the shared shell syntax (including Git Bash on Windows).
"""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


SHELL = shutil.which("zsh") or shutil.which("bash")
if os.name == "nt":
    git_bash = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Git/bin/bash.exe"
    SHELL = str(git_bash) if git_bash.is_file() else None


def shell_path(path):
    value = Path(path).resolve().as_posix()
    return "/" + value[0].lower() + value[2:] if os.name == "nt" else value


@unittest.skipUnless(SHELL, "Requires zsh or bash")
class LauncherTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.home = root / "test home"
        self.config = self.home / ".config/smoa/mac.json"
        self.config.parent.mkdir(parents=True)
        self.config.write_text('{"cycles": 2}\n')
        self.log = self.home / "calls"
        self.script = root / "launcher.sh"
        source = Path(__file__).with_name("smoa.zsh").read_text(encoding="utf-8")
        source = source.replace("[[ $(uname -s) == Darwin && $(uname -m) == arm64 ]]", "true")
        source = source.replace("[[ -t 0 && -t 1 ]]", "true")
        self.script.write_bytes(source.encode("utf-8"))
        command = self.home / ".local/bin/smoa"
        command.parent.mkdir(parents=True)
        command.write_bytes(b'''#!/bin/sh
set -eu
printf '%s\\n' "$1" >> "$HOME/calls"
if [ "$1" = benchmark ]; then
    [ ! -f "$HOME/fail-benchmark" ] || exit 7
    mkdir -p "$4"
    [ ! -f "$HOME/unconfirmed" ] || exit 0
    cp "$2" "$4/selected-config.json"
else
    [ "$3" = --prompt-file ] && [ "$4" = - ]
    cat > "$HOME/received-prompt"
fi
''')
        command.chmod(0o700)
        self.env = dict(os.environ, HOME=shell_path(self.home))

    def launch(self, *args, success=True):
        result = subprocess.run([SHELL, shell_path(self.script), *args],
                                input="Fix the bug\n", text=True, capture_output=True,
                                env=self.env, timeout=15)
        if success:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0)
        return result.stdout

    def calls(self):
        return self.log.read_text().splitlines()

    def test_first_launch_then_reuse(self):
        self.assertIn("first launch", self.launch())
        self.assertIn("welcome back", self.launch())
        self.assertEqual(self.calls(), ["benchmark", "run", "run"])
        self.assertEqual((self.home / "received-prompt").read_text(), "Fix the bug\n")

    def test_changed_config_and_explicit_recalibration(self):
        self.launch()
        self.config.write_text('{"cycles": 3}\n')
        self.assertIn("configuration changed", self.launch())
        self.assertIn("recalibration requested", self.launch("--recalibrate"))
        self.assertEqual(self.calls(), ["benchmark", "run"] * 3)

    def test_missing_selected_file_restarts_setup(self):
        self.launch()
        pointer = Path(str(self.config) + ".launcher-selected").read_text().strip()
        selected = Path(pointer)
        if os.name == "nt":
            selected = Path(pointer[1] + ":" + pointer[2:])
        selected.unlink()
        self.assertIn("saved setup missing", self.launch())
        self.assertEqual(self.calls(), ["benchmark", "run"] * 2)

    def test_unconfirmed_setup_is_not_saved(self):
        (self.home / "unconfirmed").touch()
        self.launch(success=False)
        self.assertFalse(Path(str(self.config) + ".launcher-selected").exists())
        self.assertEqual(self.calls(), ["benchmark"])

    def test_failed_recalibration_preserves_previous_selection(self):
        self.launch()
        marker = Path(str(self.config) + ".launcher-selected")
        before = marker.read_bytes()
        (self.home / "fail-benchmark").touch()
        self.launch("--recalibrate", success=False)
        self.assertEqual(marker.read_bytes(), before)
        self.assertIn("welcome back", self.launch())
        self.assertEqual(self.calls(), ["benchmark", "run", "benchmark", "run"])

    def test_custom_configuration_has_separate_selection(self):
        self.launch()
        other = self.home / "other config.json"
        other.write_text('{}\n')
        self.assertIn("first launch", self.launch(shell_path(other)))
        self.assertIn("welcome back", self.launch())
        self.assertEqual(self.calls(), ["benchmark", "run", "benchmark", "run", "run"])


if __name__ == "__main__":
    unittest.main()
