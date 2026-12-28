"""Choose a configured service before launch and stop its descendants on Ctrl+C."""
import argparse
import io
import json
import os
from pathlib import Path
import signal
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import patch

from filegnos_inventory import IndexCoverageError
import service_runtime


class ServeInventoryTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, {"HOME": str(root), "PATH": ""}, clear=True))
        self.config = root / "my setup.json"
        self.report = root / "my setup.discovery.json"
        self.config.write_text(json.dumps({"profiles": {"local": {"engine": "omlx", "model": "Inkling"}}}))
        self.args = argparse.Namespace(service=None, config=self.config, list=True)
        self.models = []
        self.engines = []
        self.inventory = self.enterContext(patch("ai_inventory.collect", return_value={
            "models": self.models, "engines": self.engines}))
        self.bins = {"opencode": "/bin/opencode"}
        self.enterContext(patch("setup_profiles.resolve_binaries", return_value=self.bins))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("Unexpected launch")))
        self.enterContext(patch("runtime_auth.prepare", side_effect=AssertionError("Unexpected authentication")))

    def listing(self):
        with patch("sys.stdout", io.StringIO()) as out, patch("builtins.input", side_effect=AssertionError):
            self.assertEqual(service_runtime.main(self.args, runtime=None), 0)
        return out.getvalue()

    def test_partial_report_and_unavailable_index_cannot_hide_saved_choices(self):
        self.report.write_text(json.dumps({"binaries": {"dwarfstar": "/private/secret/ds4-server"},
            "engines": [{"engine": "unsloth"}, {"engine": "ollama"}, {"engine": "omlx"}, None],
            "binary_hints": {"omlx": ["/private/secret"]}, "api_key": "secret"}))
        self.inventory.side_effect = IndexCoverageError("secret")
        self.config.with_name("my setup-2.discovery.json").touch()
        output = self.listing()
        for expected in ("1) local", "DwarfStar", "Unsloth Studio", "Ollama", "--bin dwarfstar=",
                         "smoa filegnos-check", "my setup-3.json'", "smoa serve --config"):
            self.assertIn(expected, output)
        self.assertNotIn("secret", output)
        self.assertNotIn("  oMLX", output)
        self.report.write_text("invalid json")
        self.assertIn("1) local", self.listing())

    def test_menu_rejects_detected_engines_as_choices_and_filters_explicit_help(self):
        self.args.list = False
        self.bins.update(dwarfstar="/bin/ds4-server", unsloth="/bin/unsloth")
        with patch("sys.stdin", io.StringIO("2\n")) as stdin, patch("sys.stderr", io.StringIO()) as menu:
            stdin.isatty = menu.isatty = lambda: True
            with self.assertRaisesRegex(ValueError, "Invalid service selection"):
                service_runtime.main(self.args, runtime=None)
            self.assertIn("DwarfStar", menu.getvalue())
            self.assertIn("Unsloth Studio", menu.getvalue())
            self.assertNotIn("2)", menu.getvalue())
        self.args.service = "ds"
        with patch("sys.stderr", io.StringIO()) as error, self.assertRaisesRegex(ValueError, "No matching"):
            service_runtime.main(self.args, runtime=None)
        self.assertIn("DwarfStar", error.getvalue())
        self.assertIn("--scan MODEL_DIR", error.getvalue())
        self.assertNotIn("Unsloth", error.getvalue())

    def test_new_and_ambiguous_matches_use_the_same_rules_as_setup(self):
        self.bins["dwarfstar"] = "/bin/ds4-server"
        self.models.append(dict(path="/one/model.gguf", aliases=["model"], format="gguf", complete=True))
        route = dict(provider="ds4", model="model", server_id="model", engine="dwarfstar")
        with patch("local_providers.read", return_value=[route]):
            self.assertIn("An exact model and route match", self.listing())
            self.models.append(dict(self.models[0], path="/two/model.gguf"))
            output = self.listing()
            self.assertIn("Multiple weights or routes", output)
            self.assertIn("--route D_M5N=ds4/model", output)


class ServiceRuntimeTest(unittest.TestCase):
    def test_bare_serve_asks_even_for_one_omlx_profile(self):
        cfg = {"profiles": {"local": {"engine": "omlx", "model": "Inkling"}}}
        with patch("sys.stderr", io.StringIO()) as menu, patch("sys.stdin", io.StringIO("1\n")):
            name, _ = service_runtime.select_profile(cfg, None, interactive=True)
        self.assertEqual(name, "local")
        self.assertIn("1) local (omlx, Inkling)", menu.getvalue())

    def test_enter_and_eof_cancel_before_launch_checks(self):
        config = Path(self.enterContext(tempfile.TemporaryDirectory())) / "mac.json"
        config.write_text(json.dumps({"profiles": {"local": {"engine": "omlx", "model": "Inkling"}}}))
        args = argparse.Namespace(service=None, config=config)
        for answer in ("\n", ""):
            with self.subTest(answer=answer), patch("sys.stdin", io.StringIO(answer)) as stdin, \
                    patch("sys.stderr", io.StringIO()) as menu:
                stdin.isatty = menu.isatty = lambda: True
                self.assertEqual(service_runtime.main(args, runtime=None), 0)
                self.assertIn("cancelled", menu.getvalue())

    def test_explicit_and_unattended_single_matches_skip_selection(self):
        cfg = {"profiles": {"local": {"engine": "omlx", "model": "Inkling"}}}
        with patch("builtins.input", side_effect=AssertionError("Unexpected selection")):
            for requested, interactive in (("omlx", True), ("local", True), (None, False)):
                name, _ = service_runtime.select_profile(cfg, requested, interactive=interactive)
                self.assertEqual(name, "local")

    @unittest.skipUnless(os.name == "posix", "Requires POSIX process groups")
    def test_real_child_and_grandchild_are_stopped_on_interrupt(self):
        import smoa
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, {"HOME": str(root)}, clear=True))
        self.enterContext(patch("service_runtime.metal.require_host"))
        self.enterContext(patch("sys.stdout", io.StringIO()))
        pid_file = root / "child.pid"
        script = (
            "import os,signal,subprocess,sys,time\n"
            "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'])\n"
            "def finish(*args):\n child.wait(timeout=5); sys.exit(0)\n"
            "signal.signal(signal.SIGTERM,finish)\n"
            f"open({str(pid_file)!r},'w').write(str(child.pid))\n"
            "while True: time.sleep(1)\n")
        server = root / "synthetic_server.py"
        server.write_text(script)
        weights = root / "weights.gguf"
        weights.write_bytes(b"synthetic-model")
        profile = dict(engine="dwarfstar", model="test-model", port=8123, backend="metal",
                       start=[sys.executable, str(server), "--metal", "-m", str(weights),
                              "--host", "127.0.0.1", "--port", "8123"])
        config = root / "mac.json"
        config.write_text(json.dumps({"profiles": {"local": profile}}))
        seen = []

        def activate(profile, proc, timeout):
            deadline = time.monotonic() + 8
            while (not pid_file.exists() or not pid_file.stat().st_size) and time.monotonic() < deadline:
                if proc.poll() is not None:
                    self.fail("Synthetic parent exited before its child started")
                time.sleep(.02)
            self.assertTrue(pid_file.exists())
            seen.extend([proc.pid, int(pid_file.read_text())])
            os.kill(os.getpid(), signal.SIGINT)

        runtime = types.SimpleNamespace(occupied=lambda port: False, activate=activate, stop=smoa.stop)
        args = argparse.Namespace(service="local", config=config)
        self.assertEqual(service_runtime.main(args, runtime), 130)
        self.assertEqual(len(seen), 2)
        for pid in seen:
            with self.assertRaises(ProcessLookupError):
                os.kill(pid, 0)


if __name__ == "__main__":
    unittest.main()
