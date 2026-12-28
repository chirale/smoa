"""Run both unmodified downloads, the installed CLI and a private Filegnos service."""
from importlib.util import find_spec
import json
import os
from pathlib import Path
import pty
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import installer
from test import test_discovery
from test.fixtures.index_service import FilegnosService


ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(find_spec("filegnos"), "Put Filegnos on PYTHONPATH to test the launcher")
class LauncherTest(FilegnosService, unittest.TestCase):
    def test_standalone_install_and_repeat_use_the_current_cache_and_index(self):
        import filegnos

        zsh = shutil.which("zsh")
        fixture = test_discovery.DiscoveryTest()
        with patch.object(tempfile, "tempdir", "/tmp"):  # Short Unix socket paths on macOS.
            fixture.setUp(fake_filegnos=False)
        self.addCleanup(fixture.doCleanups)
        home = fixture.home
        project = fixture.repo.rename(home / "project with spaces")
        old = home / ".cache/smoa/launcher-source-v16/smoa.py"
        old.parent.mkdir(parents=True)
        old.write_text("raise SystemExit(60)")

        # Supply the current checkout offline, with no network or user tools.
        for name in installer.FILES:
            copy = home / "source" / name
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, copy)
        for name, body in {
            "git": 'if [ "$1" = --version ]; then exit 0; fi\n'
                   '[ "$1" = clone ] && [ ! -e "$5" ] && cp -R "$HOME/source" "$5"',
            "python3": 'exec "$TEST_PYTHON" "$@"',
            "uv": "exit 91", "curl": "exit 91", "python": "exit 91",
            "ds4-server": ': > "$HOME/engine-started"',
        }.items():
            tool = home / "bin" / name
            tool.write_text("#!/bin/sh\n" + body + "\n")
            tool.chmod(0o700)
        index = self.serve(home / "bin", home / "DS4")
        roots = index.status()["roots"]
        env = dict(HOME=str(home), TEST_PYTHON=sys.executable, PATH=str(home / "bin") + os.pathsep + os.defpath,
                   PYTHONPATH=str(Path(filegnos.__file__).resolve().parents[1]), PYTHONNOUSERSITE="1",
                   PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
        _, cli = installer.locations()
        for shell, name in ((["/bin/sh"], "install_prompt.sh"),
                            ([zsh, "-f"] if zsh else ["/bin/sh"], "install_prompt.zsh")):
            script = shutil.copyfile(ROOT / name, home / name)
            master, slave = pty.openpty()
            try:
                # Approve installation but never additional scans, even on a developer Mac.
                os.write(master, "sì\nn\n".encode())
                result = subprocess.run([*shell, script], cwd=project, env=env, stdin=slave, stdout=slave,
                                        stderr=subprocess.PIPE, text=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr)
            finally:
                os.close(master)
                os.close(slave)
            report = json.loads(subprocess.check_output([cli, "inventory", "--json"], cwd=project,
                                                        env=env, timeout=20))
            self.assertTrue(any("dwarfstar" in row["format_candidates"] for row in report["models"]))
        self.assertTrue((old.parent.parent / installer.LAUNCHER_CACHE / "smoa.py").is_file())
        self.assertEqual(old.read_text(), "raise SystemExit(60)")
        self.assertEqual(roots, index.status()["roots"])
        self.assertFalse((home / "engine-started").exists())
