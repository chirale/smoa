"""Install in a temporary home. Connections to engines are always excluded."""
from pathlib import Path
import contextlib
import io
import json
import os
import pty
import subprocess as sp
import sys
import tempfile
import unittest
from unittest.mock import patch

import installer
from test.fixtures.filegnos import fake_filegnos
import smoa


class InstallTest(unittest.TestCase):
    def setUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = root/"test account"
        self.repo = root/"local project"
        self.home.mkdir()
        (self.repo/".git").mkdir(parents=True)
        self.enterContext(contextlib.chdir(root))
        self.enterContext(patch.dict(os.environ, {"HOME":str(self.home),"PATH":"/usr/bin:/bin",
                                                 "TMPDIR":str(root.parent), "PYTHONDONTWRITEBYTECODE":"1"}, clear=True))
        self.enterContext(fake_filegnos())
        self.addCleanup(os.umask,os.umask(0o077))
        (self.home/".zsh_history").write_text("omlx serve --port 8894 --api-key NO_SECRETS\n")
        self.target=installer.config_path()
        self.details=self.target.with_name("mac.discovery.json")
        self.dest,self.launcher=installer.locations()

    def install(self,keys,*options):
        with contextlib.ExitStack() as stack:
            master,slave=pty.openpty()
            stack.callback(os.close,master)
            stack.callback(os.close,slave)
            os.write(master,keys.encode())
            return sp.run([sys.executable,"-B",str(smoa.ROOT/"smoa.py"),"install",*options],
                          stdin=slave, capture_output=True,text=True,timeout=10)

    def test_auto_and_reinstall(self):
        result=self.install("3\n"+str(self.repo)+"\n")
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn("history",result.stderr)
        self.assertEqual(json.loads(self.target.read_text())["repository"],str(self.repo))
        self.assertEqual(json.loads(self.details.read_text())["history_mode"],"excluded")
        self.assertTrue(os.access(self.launcher,os.X_OK))
        for doc in ("docs/MODELS.md", "docs/ARCHITECTURE.md", "docs/quadrants.svg",
                    "docs/metal-m4-joule-per-token.csv", "docs/example/cycle-2/plan.md",
                    "calibration_exchange.py", "calibrations/README.md"):
            self.assertEqual((self.dest/doc).read_bytes(),(smoa.ROOT/doc).read_bytes())
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o600)
        help_run=sp.run([self.launcher,"--help"],capture_output=True,timeout=5,text=True)
        self.assertEqual(help_run.returncode,0,help_run.stderr)
        self.assertIn("discover",help_run.stdout)
        before=self.details.read_bytes()
        self.target.write_text('{"custom":true}')
        again=self.install("2\n")
        self.assertEqual(again.returncode,0,again.stderr)
        self.assertEqual(self.target.read_text(),'{"custom":true}')
        self.assertEqual(self.details.read_bytes(),before)
        self.assertNotIn("How should",again.stderr)

    def test_optin_and_no_future_permission(self):
        result=self.install("9\n2\n","--repo",self.repo)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn("Choose 1",result.stderr)
        info=json.loads(self.details.read_text())
        self.assertEqual(info["matches_by_service"],{"omlx":1})
        self.assertNotIn("NO_SECRETS",self.details.read_text()+self.target.read_text())
        weights = self.home / "models/fixture.gguf"
        weights.parent.mkdir()
        weights.write_bytes(b"GGUF" + bytes(80))
        inv=sp.run([self.launcher,"discover","--inventory-only"],stdin=sp.DEVNULL,
                   capture_output=True,text=True,timeout=5)
        self.assertEqual(inv.returncode,0,inv.stderr)
        report = json.loads(inv.stdout)
        self.assertEqual(report["history_mode"], "excluded")
        # On case-insensitive volumes the first matching root can be "Models".
        roots = report["filegnos"]["indexed_roots"]
        self.assertEqual(len(roots), 1)
        self.assertTrue(weights.parent.samefile(roots[0]), roots)
        self.assertEqual(len(report["models"]), 1)
        self.assertTrue(weights.samefile(report["models"][0]["path"]), report["models"])

    def test_cancel_before_scan(self):
        result=self.install("0\n")
        self.assertEqual(result.returncode,0)
        self.assertFalse(any(p.exists() for p in (self.target,self.details,self.launcher,self.dest)))

    def test_non_interactive_optout(self):
        proc=sp.run([sys.executable,"-B",str(smoa.ROOT/"smoa.py"),"install","--repo",str(self.repo)],
                    input="2\n",capture_output=True,text=True,timeout=10)
        self.assertEqual(proc.returncode,0,proc.stderr)
        self.assertEqual(json.loads(self.details.read_text())["history_files"],0)
        card_help = sp.run([self.launcher, "launcher-check", "--help"],
                           capture_output=True, text=True, timeout=5)
        self.assertEqual(card_help.returncode, 0, card_help.stderr)
        self.assertIn("--html", card_help.stdout)
        self.assertIn("--json", card_help.stdout)
        serve_help = sp.run([self.launcher, "serve", "--help"],
                            capture_output=True, text=True, timeout=5)
        self.assertEqual(serve_help.returncode, 0, serve_help.stderr)
        self.assertIn("--config", serve_help.stdout)
        for module in ("runtime_auth.py", "service_runtime.py", "filegnos_inventory.py"):
            self.assertEqual((self.dest/module).read_bytes(), (smoa.ROOT/module).read_bytes())
        self.assertFalse((self.dest / "test").exists())

    def test_does_not_replace_other_program(self):
        self.launcher.parent.mkdir(parents=True)
        self.launcher.write_text("another command")
        result=self.install("1\n")
        self.assertNotEqual(result.returncode,0)
        self.assertEqual(self.launcher.read_text(),"another command")
        self.assertFalse(self.target.exists())
        self.assertNotIn("Include cleanup", result.stderr)
        self.assertNotIn("BEGIN SMOA SETUP PROMPT", result.stdout)

    def test_modified_build_suggests_manual_preview_without_assistant_cleanup(self):
        installer.install_program(self.dest, self.launcher)
        old = self.dest / "smoa.py"
        old.write_text("previous build")
        result = self.install("y\nn\n", "--repo", self.repo)
        self.assertEqual(result.returncode, 1)
        self.assertIn("locally changed files", result.stderr)
        self.assertIn("uninstall.sh --dry-run", result.stderr)
        self.assertNotIn("BEGIN SMOA SETUP PROMPT", result.stdout)
        self.assertNotIn("Press c", result.stderr)
        self.assertNotIn("BEGIN SMOA SUPPORT PROMPT", result.stderr)
        self.assertEqual(old.read_text(), "previous build")
        self.assertFalse(self.target.exists())

    def test_resolution_without_history(self):
        # Two macOS cases where configuration replaces history hints.
        ds=self.home/"Developer/ds4"
        (ds/"gguf").mkdir(parents=True)
        (ds/"ds4-server").write_text("simulated")
        (ds/"ds4-server").chmod(0o700)
        (ds/"gguf/Mistral-5-Nano.gguf").write_bytes(b"GGUF"+bytes(80))
        bin_dir=self.home/".local/bin"
        bin_dir.mkdir(parents=True)
        (bin_dir/"ds4-server").symlink_to(ds/"ds4-server")
        root=self.home/"custom-mlx"
        model=root/"mlx-community/Inkling-2-Mini"
        model.mkdir(parents=True)
        (model/"config.json").write_text("{}")
        (model/"model.safetensors").write_bytes(b"test")
        os.environ["OMLX_MODEL_DIR"]=str(root)
        file=self.home/".config/opencode/opencode.json"
        file.parent.mkdir(parents=True)
        file.write_text(json.dumps({"providers":{"omlx":{"settings":{"baseURL":"http://localhost:8210/v1"},
            "models":{"ink":{"modelID":"mlx-community/Inkling-2-Mini"}}}}}))
        with patch("discovery.default_history",side_effect=AssertionError), \
             patch("history_hints.collect",side_effect=AssertionError), \
             patch("socket.socket",side_effect=AssertionError), \
             patch("subprocess.Popen",side_effect=AssertionError), \
             patch("sys.argv",["smoa.py","install","--repo",str(self.repo),"--no-history"]), \
             contextlib.redirect_stderr(io.StringIO()),contextlib.redirect_stdout(io.StringIO()):
            smoa.main()
        conf=json.loads(self.target.read_text())["profiles"]
        self.assertEqual(conf["D_M5N"]["cwd"],str(ds))
        self.assertIn(str(ds/"gguf/Mistral-5-Nano.gguf"),conf["D_M5N"]["start"])
        self.assertEqual(conf["X_I2M"]["start"][-1],str(root))


if __name__=="__main__":
    unittest.main()
