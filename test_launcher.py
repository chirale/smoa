"""Exercise the standalone prompt launchers without downloads or real setup."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import installer


ROOT = Path(__file__).resolve().parent
SHELL = shutil.which("sh") if os.name == "posix" else None
POWERSHELL = shutil.which("pwsh") or shutil.which("powershell")
PROMPT = ("Install Filegnos if missing, start its local service if needed and use its existing "
          "index to find AI applications and models for the SMoA setup prompt? [y/N]")
FAKE_APP = """import json, os, sys
with open(os.environ["SMOA_TEST_LOG"], "a", encoding="utf-8") as file:
    print(json.dumps([sys.dont_write_bytecode, *sys.argv]), file=file)
if os.environ.get("SMOA_TEST_FAIL"):
    sys.exit(7)
print("BEGIN SMOA SETUP PROMPT")
"""


class LaunchContractTest(unittest.TestCase):
    def test_standalone_downloads_share_the_same_consent_and_cache(self):
        # Both raw GitHub shell downloads must work on their own, without a symlink.
        self.assertEqual((ROOT / "install_prompt.sh").read_bytes(), (ROOT / "install_prompt.zsh").read_bytes())
        for extension in ("sh", "zsh", "ps1"):
            with self.subTest(extension=extension):
                text = (ROOT / f"install_prompt.{extension}").read_text(encoding="utf-8")
                self.assertEqual(text.count(PROMPT), 1)
                self.assertIn(installer.LAUNCHER_CACHE, text)
                self.assertIn("https://github.com/chirale/smoa.git", text)
                self.assertEqual(text.count("prepare-setup"), 1)
                self.assertNotIn("credentials", text)


class LauncherFixture:
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root / "test home"
        self.project = self.home / "project with spaces & 'quotes'"
        self.project.mkdir(parents=True)
        self.directory = self.root / "launcher files"
        self.directory.mkdir()
        self.source = self.directory / "smoa.py"
        self.source.write_text(FAKE_APP, encoding="utf-8")
        shutil.copyfile(ROOT / "filegnos_setup.py", self.directory / "filegnos_setup.py")
        self.log = self.home / "calls"
        self.cache = self.home / ".cache/smoa" / installer.LAUNCHER_CACHE
        self.env = dict(os.environ, HOME=str(self.home), USERPROFILE=str(self.home), SMOA_TEST_LOG=str(self.log),
                        SMOA_TEST_PYTHON=sys.executable)
        self.env.pop("SMOA_TEST_FAIL", None)

    def launch(self, *args, answer="yes\n", code=0):
        proc = subprocess.run([*self.command, str(self.script), *args], env=self.env, cwd=self.project,
                              input=answer, text=True, capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, code, proc.stdout + proc.stderr)
        return proc.stdout

    def assert_handoff(self, output, source=None, times=1):
        self.assertIn(PROMPT, output)
        self.assertEqual(output.count("BEGIN SMOA SETUP PROMPT"), 1)
        calls = [json.loads(row) for row in self.log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(calls, [[True, str(source or self.source), "prepare-setup", "--repo",
                                  str(self.project), "--launcher", str(self.script)]] * times)

    def test_acceptance_uses_exact_argv_and_preserves_artifacts_on_repeat(self):
        config = self.home / ".config/smoa/mac.json"
        config.parent.mkdir(parents=True)
        paths = [config, config.with_suffix(".discovery.json"), config.with_suffix(".json.bck"),
                 config.with_suffix(".json.card.html"), config.with_suffix(".json.launcher-selected")]
        for path in paths:
            path.write_bytes(b"existing draft or backup")
        self.assert_handoff(self.launch())
        self.assert_handoff(self.launch(answer="Y\n"), times=2)
        self.assertEqual(set(config.parent.iterdir()), set(paths))
        for path in paths:
            self.assertEqual(path.read_bytes(), b"existing draft or backup")
        self.assertFalse(self.cache.exists())

    def test_refusal_precedes_bootstrap(self):
        self.source.unlink()
        for answer in ("n\n", "\n", "unexpected\n", ""):
            with self.subTest(answer=answer):
                self.assertNotIn("BEGIN SMOA SETUP PROMPT", self.launch(answer=answer))
                self.assertFalse(self.log.exists())
                self.assertFalse(self.cache.exists())
                self.assertFalse((self.home / ".config/smoa").exists())

    def test_failure_is_propagated_without_handoff(self):
        self.env["SMOA_TEST_FAIL"] = "1"
        self.assertNotIn("BEGIN SMOA SETUP PROMPT", self.launch(code=7))
        self.assertEqual(len(self.log.read_text().splitlines()), 1)
        self.assertFalse((self.home / ".config/smoa").exists())


@unittest.skipUnless(SHELL, "Requires a POSIX shell")
class ShellLauncherTest(LauncherFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.bin = self.home / "active environment/bin"
        self.bin.mkdir(parents=True)
        self.env["PATH"] = str(self.bin) + os.pathsep + os.defpath
        self.command = [SHELL]
        self.script = self.directory / "install_prompt.sh"
        self.copy_script()
        self.executable("python3", 'exec "$SMOA_TEST_PYTHON" "$@"')
        for name in ("git", "python", "uv", "curl"):
            self.executable(name, "exit 91")

    def copy_script(self):
        text = (ROOT / self.script.name).read_text(encoding="utf-8")
        self.script.write_text(text.replace("[ -t 0 ] && [ -t 1 ]", "true"), encoding="utf-8")

    def executable(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/sh\nset -eu\n" + body + "\n")
        path.chmod(0o700)

    def test_unmodified_script_refuses_piped_input(self):
        shutil.copyfile(ROOT / self.script.name, self.script)
        self.assertNotIn("[y/N]", self.launch(code=1))
        self.assertFalse(self.log.exists())

    def test_arguments_rejected_before_setup(self):
        for arg in ("--help", "--", "--rediscover", "custom config.json"):
            with self.subTest(arg=arg):
                self.assertNotIn("[y/N]", self.launch(arg, code=1))
                self.assertFalse(self.log.exists())

    def test_zsh_download_honors_its_own_path_and_italian_answer(self):
        self.command = [shutil.which("zsh") or SHELL]
        self.script = self.directory / "install_prompt.zsh"
        self.copy_script()
        self.assert_handoff(self.launch(answer="sì\n"))

    def test_adjacent_checkout_wins_over_cache_and_activated_python_wins_over_shims(self):
        self.cache.mkdir(parents=True)
        (self.cache / "smoa.py").write_text("raise SystemExit(60)")
        shim = self.home / ".asdf/shims/python3"
        shim.parent.mkdir(parents=True)
        shim.write_text("#!/bin/sh\nexit 61\n")
        shim.chmod(0o700)
        self.assert_handoff(self.launch())

    def test_standalone_clones_once_and_preserves_earlier_versions(self):
        old = self.cache.with_name("launcher-source-v10") / "user-file"
        old.parent.mkdir(parents=True)
        old.write_text("unchanged")
        self.source.rename(self.home / "fixture")
        self.executable("git", """
if [ "$1" = --version ]; then exit 0; fi
printf '%s\\n' "$@" >> "$HOME/clone-arguments"
mkdir "$5"
cp "$HOME/fixture" "$5/smoa.py"
cp "$SMOA_PROBE" "$5/filegnos_setup.py"
""")
        self.env["SMOA_PROBE"] = str(self.directory / "filegnos_setup.py")
        self.assert_handoff(self.launch(), self.cache / "smoa.py")
        self.assert_handoff(self.launch(), self.cache / "smoa.py", times=2)
        self.assertEqual((self.home / "clone-arguments").read_text().splitlines(),
                         ["clone", "--depth", "1", "https://github.com/chirale/smoa.git", str(self.cache)])
        self.assertEqual(old.read_text(), "unchanged")

    def test_incomplete_cache_is_preserved_and_stops_before_handoff(self):
        self.source.unlink()
        self.cache.mkdir(parents=True)
        self.assertNotIn("BEGIN SMOA SETUP PROMPT", self.launch(code=1))
        self.assertFalse(self.log.exists())

    def test_uv_bootstrap_uses_managed_python_when_no_interpreter_is_suitable(self):
        self.executable("python3", "exit 1")
        self.executable("uv", """
printf '%s\\n' "$*" >> "$HOME/uv-calls"
if [ "$2" = find ]; then printf '%s\\n' "$SMOA_TEST_PYTHON"; fi
""")
        self.assert_handoff(self.launch())
        self.assertEqual((self.home / "uv-calls").read_text().splitlines(),
                         ["python install 3.14", "python find --managed-python 3.14"])


@unittest.skipUnless(POWERSHELL, "Requires PowerShell")
class PowerShellLauncherTest(LauncherFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.command = [POWERSHELL, "-NoLogo", "-NoProfile", "-File"]
        self.script = self.directory / "install_prompt.ps1"
        text = (ROOT / self.script.name).read_text(encoding="utf-8")
        # Leave native process invocation and quoting intact. Keep this test offline.
        text = text.replace("[Console]::IsInputRedirected -or [Console]::IsOutputRedirected", "$false")
        # PowerShell can return several applications for the same command.
        text = text.replace("Get-Command $name -CommandType Application -ErrorAction SilentlyContinue",
                            "@(@{ Source = $env:SMOA_TEST_PYTHON }, @{ Source = 'unused-python' })")
        text = text.replace("if (-not $python) {", "if (-not $python) { throw 'Unexpected bootstrap'\n")
        text = text.replace("& git clone", "throw 'Unexpected download'\n        & git clone")
        self.script.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
