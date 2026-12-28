"""Configured service selection and owned process cleanup, without inference."""
import argparse
import copy
import io
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import Mock, patch

import service_runtime


class ServiceRuntimeTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch("pathlib.Path.home", return_value=self.root))
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.enterContext(patch("service_runtime.metal.require_host"))
        self.enterContext(patch("sys.stdin.isatty", return_value=False))
        self.enterContext(patch("sys.stderr.isatty", return_value=False))
        self.output = self.enterContext(patch("sys.stdout", io.StringIO()))
        self.auth = types.SimpleNamespace(prepare=Mock(side_effect=lambda profile, **kwargs: copy.deepcopy(profile)),
                                         persist=Mock(return_value=None))
        self.enterContext(patch.dict(sys.modules, {"runtime_auth": self.auth}))
        self.executable = self.root / "ds4-server"
        self.executable.write_text("#!/bin/sh\nexit 0\n")
        self.executable.chmod(0o700)
        self.weights = self.root / "weights.gguf"
        self.weights.write_bytes(b"synthetic-model")
        self.profile = dict(engine="dwarfstar", model="test-model", port=8123, backend="metal",
                            start=[str(self.executable), "--metal", "-m", str(self.weights),
                                   "--host", "127.0.0.1", "--port", "8123"])
        self.cfg = {"profiles": {"local": self.profile}}
        self.config = self.root / "mac.json"
        self.args = argparse.Namespace(service=None, config=self.config)
        self.runtime = types.SimpleNamespace(occupied=Mock(return_value=False),
            profile_key=Mock(return_value="synthetic-secret"), activate=Mock(), stop=Mock(),
            api=Mock(return_value={"data": [{"id": "test-model"}]}), check_models=Mock())
        self.process = Mock(pid=4321)
        self.process.wait.return_value = 0

    def save(self):
        self.config.write_text(json.dumps(self.cfg))

    def run_service(self):
        self.save()
        with patch("service_runtime.subprocess.Popen", return_value=self.process) as launch:
            result = service_runtime.main(self.args, self.runtime)
        return result, launch

    def test_single_profile_starts_without_project_or_opencode_questions(self):
        with patch("builtins.input", side_effect=AssertionError("Unexpected question")):
            result, launch = self.run_service()
        self.assertEqual(result, 0)
        self.assertEqual(launch.call_args.args[0], self.profile["start"])
        self.assertTrue(launch.call_args.kwargs["start_new_session"])
        self.assertEqual(launch.call_args.kwargs["stdin"], subprocess.DEVNULL)
        self.assertNotIn("stdout", launch.call_args.kwargs)
        self.assertNotIn("shell", launch.call_args.kwargs)
        self.runtime.activate.assert_called_once()
        self.runtime.stop.assert_called_once_with(self.process, 20)
        self.assertIn("PID 4321", self.output.getvalue())
        self.assertIn("Ctrl+C", self.output.getvalue())
        self.auth.persist.assert_called_once()

    def test_ds_alias_and_explicit_profile_resolve_without_questions(self):
        for selected in ("ds", "dwarfstar", "local"):
            with self.subTest(selected=selected):
                name, profile = service_runtime.select_profile(self.cfg, selected, interactive=False)
                self.assertEqual(name, "local")
                self.assertEqual(profile, self.profile)
                self.assertIsNot(profile, self.profile)

    def test_multiple_profiles_ask_only_for_actual_selection(self):
        self.cfg["profiles"]["second"] = dict(self.profile, model="other")
        with patch("builtins.input", return_value="2") as ask:
            name, _ = service_runtime.select_profile(self.cfg, "ds", interactive=True)
        self.assertEqual(name, "second")
        ask.assert_called_once()
        with self.assertRaisesRegex(ValueError, "exact profile name"):
            service_runtime.select_profile(self.cfg, "ds", interactive=False)
        with patch("builtins.input", return_value=""), self.assertRaisesRegex(ValueError, "cancelled"):
            service_runtime.select_profile(self.cfg, "ds", interactive=True)

    def test_unknown_or_absent_engine_never_falls_back_to_another(self):
        for name in ("unknown", "omlx", "unsloth"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                service_runtime.select_profile(self.cfg, name, interactive=False)

    def test_splash_requires_exact_model_setting_in_omlx(self):
        base = self.root / "custom omlx"
        base.mkdir()
        profile = dict(self.profile, engine="omlx", model="inkling", start=[str(self.executable),
            "serve", "--headless", "--base-path", str(base)])
        cfg = {"profiles": {"managed": profile}}
        with self.assertRaisesRegex(ValueError, "No configured oMLX model selects Splash"):
            service_runtime.select_profile(cfg, "splash", interactive=False)
        (base / "model_settings.json").write_text(json.dumps({"models": {"different": {"external_engine": "splash"}}}))
        with self.assertRaises(ValueError):
            service_runtime.select_profile(cfg, "splash", interactive=False)
        (base / "model_settings.json").write_text(json.dumps({"models": {"inkling": {"external_engine": "splash"}}}))
        name, result = service_runtime.select_profile(cfg, "splash", interactive=False)
        self.assertEqual(name, "managed")
        self.assertEqual(result["engine"], "omlx")

    def test_invalid_launch_or_secret_arguments_fail_before_credentials(self):
        variants = [dict(start=["missing"]), dict(port=True), dict(model=""), dict(cwd="relative"),
                    dict(backend="cpu"), dict(api_key="synthetic-secret"),
                    dict(start=[*self.profile["start"], "--api-key=synthetic-secret"]),
                    dict(start=[*self.profile["start"], "--host", "0.0.0.0"])]
        for change in variants:
            with self.subTest(change=change):
                self.cfg["profiles"]["local"] = dict(self.profile, **change)
                self.save()
                with patch("service_runtime.subprocess.Popen") as launch, self.assertRaises(ValueError) as error:
                    service_runtime.main(self.args, self.runtime)
                self.assertNotIn("synthetic-secret", str(error.exception))
                launch.assert_not_called()
        self.auth.prepare.assert_not_called()

    def test_occupied_service_is_checked_but_never_owned_or_stopped(self):
        self.runtime.occupied.return_value = True
        result, launch = self.run_service()
        self.assertEqual(result, 0)
        launch.assert_not_called()
        self.runtime.stop.assert_not_called()
        self.runtime.activate.assert_not_called()
        self.assertTrue(self.auth.prepare.call_args.kwargs["active"])
        self.runtime.check_models.assert_called_once()
        self.assertIn("original owner", self.output.getvalue())

    def test_port_race_never_starts_second_server(self):
        self.runtime.occupied.side_effect = [False, True]
        self.save()
        with patch("service_runtime.subprocess.Popen") as launch, self.assertRaisesRegex(RuntimeError, "became occupied"):
            service_runtime.main(self.args, self.runtime)
        launch.assert_not_called()
        self.runtime.stop.assert_not_called()

    def test_selected_key_is_in_child_environment_only(self):
        self.profile["key_env"] = "DS_KEY"
        result, launch = self.run_service()
        self.assertEqual(result, 0)
        self.assertEqual(launch.call_args.kwargs["env"]["DS_KEY"], "synthetic-secret")
        self.assertNotIn("DS_KEY", os.environ)
        self.assertNotIn("synthetic-secret", self.config.read_text() + self.output.getvalue())

    def test_public_placeholder_is_not_passed_as_server_password(self):
        self.profile.update(key_env="DS_KEY", auth_default="dsv4-local")
        with patch.dict(os.environ, {"DS_KEY": "old-private-value"}):
            _, launch = self.run_service()
            self.assertEqual(os.environ["DS_KEY"], "old-private-value")
        self.assertNotIn("DS_KEY", launch.call_args.kwargs["env"])
        self.runtime.profile_key.assert_not_called()

    def test_rejected_api_repairs_auth_without_starting_another_server(self):
        self.runtime.activate.side_effect = [RuntimeError("/api/inference/status returned HTTP 401"), None]
        result, launch = self.run_service()
        self.assertEqual(result, 0)
        launch.assert_called_once()
        self.assertEqual(self.runtime.activate.call_count, 2)
        self.assertEqual([call.kwargs["active"] for call in self.auth.prepare.call_args_list], [False, True])
        self.auth.persist.assert_called_once()

    def test_startup_error_stops_owned_process_without_auth_or_config_change(self):
        self.runtime.activate.side_effect = RuntimeError("Wrong model")
        with self.assertRaisesRegex(RuntimeError, "Wrong model"):
            self.run_service()
        self.assertEqual(self.auth.prepare.call_count, 1)
        self.runtime.stop.assert_called_once()
        self.auth.persist.assert_not_called()

    def test_interrupt_stops_owned_process_and_restores_handlers(self):
        for sig in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(sig=sig):
                self.runtime.stop.reset_mock()
                previous = signal.getsignal(sig)
                self.runtime.activate.side_effect = lambda *args: os.kill(os.getpid(), sig)
                result, _ = self.run_service()
                self.assertEqual(result, 128 + sig)
                self.runtime.stop.assert_called_once()
                self.assertEqual(signal.getsignal(sig), previous)
        self.auth.persist.assert_not_called()

    def test_cli_accepts_default_or_explicit_saved_config(self):
        parser = argparse.ArgumentParser()
        service_runtime.add_command(parser.add_subparsers(dest="mode"))
        args = parser.parse_args(["serve", "ds", "--config", str(self.config)])
        self.assertEqual(args.service, "ds")
        self.assertEqual(args.config, self.config)
        self.assertIsNone(parser.parse_args(["serve"]).service)

    def test_smoa_cli_dispatches_serve_and_propagates_exit_status(self):
        import smoa
        from test.fixtures.filegnos import fake_filegnos
        self.enterContext(fake_filegnos())
        for result in (0, 130):
            with self.subTest(result=result), patch("service_runtime.main", return_value=result) as serve:
                with patch.object(sys, "argv", ["smoa", "serve", "ds", "--config", str(self.config)]), patch("os.umask"):
                    if result:
                        with self.assertRaises(SystemExit) as stopped:
                            smoa.main()
                        self.assertEqual(stopped.exception.code, result)
                    else:
                        self.assertEqual(smoa.main(), 0)
                self.assertEqual(serve.call_args.args[0].service, "ds")
                self.assertEqual(serve.call_args.args[0].config, self.config)
                self.assertIs(serve.call_args.kwargs["runtime"], smoa)

    @unittest.skipUnless(os.name == "posix", "Requires POSIX process groups")
    def test_real_child_and_grandchild_are_stopped_on_interrupt(self):
        import smoa
        pid_file = self.root / "child.pid"
        script = (
            "import os,signal,subprocess,sys,time\n"
            "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'])\n"
            "def finish(*args):\n child.wait(timeout=5); sys.exit(0)\n"
            "signal.signal(signal.SIGTERM,finish)\n"
            f"open({str(pid_file)!r},'w').write(str(child.pid))\n"
            "while True: time.sleep(1)\n")
        server = self.root / "synthetic_server.py"
        server.write_text(script)
        self.profile["start"] = [sys.executable, str(server), "--metal", "-m", str(self.weights),
                                  "--host", "127.0.0.1", "--port", "8123"]
        self.save()
        self.runtime.stop = smoa.stop
        seen = []

        def activate(profile, proc, timeout):
            deadline = time.monotonic() + 8
            while not pid_file.exists() and time.monotonic() < deadline:
                if proc.poll() is not None:
                    self.fail("Synthetic parent exited before its child started")
                time.sleep(.02)
            self.assertTrue(pid_file.exists())
            seen.extend([proc.pid, int(pid_file.read_text())])
            os.kill(os.getpid(), signal.SIGINT)

        self.runtime.activate.side_effect = activate
        self.assertEqual(service_runtime.main(self.args, self.runtime), 130)
        for pid in seen:
            with self.assertRaises(ProcessLookupError):
                os.kill(pid, 0)


if __name__ == "__main__":
    unittest.main()
