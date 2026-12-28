"""Preparation tests never install packages or contact a user's Filegnos service."""
from contextlib import closing, redirect_stderr
from importlib.util import find_spec
import io
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import filegnos_setup as setup


class PrepareTest(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory(dir="/tmp"))).resolve() / "user home"
        self.home.mkdir()
        self.addCleanup(os.umask, os.umask(0o077))
        self.enterContext(patch.object(Path, "home", return_value=self.home))
        self.which = self.enterContext(patch("filegnos_setup.shutil.which", return_value=None))
        self.socket = self.home / ".filegnos" / "run" / "index.sock"
        self.run = self.enterContext(patch.object(subprocess, "run", side_effect=self.command))
        self.spawn = self.enterContext(patch.object(subprocess, "Popen", side_effect=self.start))
        self.clients = {sys.executable}
        self.answers = {"capabilities": {"api_version": 1},
                        "status": {"schema_version": 1, "roots": [{"path": "private"}]}}

    def endpoint(self):
        self.socket.parent.mkdir(parents=True, exist_ok=True)
        self.socket.write_bytes(b"existing endpoint")

    def start(self, argv, **kwargs):
        self.assertEqual(argv[1:], ["-B", "-m", "filegnos", "serve", "--enrich-batch", "0"])
        for key in ("stdin", "stdout", "stderr"):
            self.assertEqual(kwargs[key], subprocess.DEVNULL)
        self.endpoint()
        return Mock(**{"poll.return_value": None})

    def command(self, argv, **kwargs):
        self.assertGreater(kwargs["timeout"], 0)
        self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
        self.assertTrue(kwargs["capture_output"])
        self.assertEqual(kwargs["cwd"], Path(setup.__file__).resolve().parent)
        self.assertNotIn("shell", kwargs)
        if "-c" in argv:
            return subprocess.CompletedProcess(argv, int(argv[0] not in self.clients))
        if "venv" in argv:
            python = setup.managed_python()
            self.assertEqual(argv[-1], str(python.parent.parent))
            python.parent.mkdir(parents=True)
            (python.parent.parent / "pyvenv.cfg").touch()
            python.touch()
        elif "pip" in argv:
            self.assertEqual(argv[0], str(setup.managed_python()))
            self.assertIn("--isolated", argv)
            self.assertIn("--require-virtualenv", argv)
            self.assertTrue(argv[-1].startswith("https://github.com/chirale/filegnos/archive/"))
            self.assertRegex(argv[-1], r"/[0-9a-f]{40,64}\.zip#sha256=[0-9a-f]{64}$")
            self.clients.add(argv[0])
        else:
            self.assertIn(argv[0], self.clients)
            self.assertEqual(argv[1:-1], ["-B", "-m", "filegnos", "request"])
            method = json.loads(argv[-1])["method"]
            answer = {"jsonrpc": "2.0", "id": 1, "result": self.answers[method]}
            return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(answer).encode())
        return subprocess.CompletedProcess(argv, 0)

    def test_existing_client_and_service_never_install_scan_or_expose_paths(self):
        self.endpoint()
        self.assertEqual(setup.prepare(), {"python": sys.executable, "installed": False,
                                           "service": "reused", "indexed_roots": 1})
        self.spawn.assert_not_called()
        self.assertFalse(setup.managed_python().parent.exists())
        self.assertEqual(self.socket.read_bytes(), b"existing endpoint")

    def test_launcher_requires_venv_support_only_when_it_would_need_to_install(self):
        with patch.object(setup, "find_spec", side_effect=lambda name: name == "venv"), \
                patch.object(setup, "existing_interpreter", return_value=None) as existing:
            self.assertFalse(setup.launcher_python_available())
            existing.return_value = setup.managed_python()
            self.assertTrue(setup.launcher_python_available())
        self.run.assert_not_called()
        self.spawn.assert_not_called()

    def test_first_prepare_installs_in_managed_venv_then_reuses_it(self):
        self.clients.clear()
        self.answers["status"]["roots"] = []
        first = setup.prepare()
        self.assertEqual(first, {"python": str(setup.managed_python()), "installed": True,
                                 "service": "started", "indexed_roots": 0})
        self.assertEqual(setup.prepare(), {**first, "installed": False, "service": "reused"})
        self.spawn.assert_called_once()
        self.assertEqual(self.spawn.call_args.args[0][0], first["python"])
        for name in ("venv", "pip"):
            self.assertEqual(sum(name in call.args[0] for call in self.run.call_args_list), 1)

    def test_existing_filegnos_tool_venv_on_path_is_reused_without_installing(self):
        self.endpoint()
        env = self.home.resolve() / "tools" / "filegnos"
        python = env / "bin/python"
        python.parent.mkdir(parents=True)
        python.touch()
        (env / "pyvenv.cfg").touch()
        command = python.with_name("filegnos")
        command.touch()
        self.which.return_value = str(command)
        self.clients = {str(python)}
        self.assertEqual(setup.prepare(), {"python": str(python), "installed": False,
                                           "service": "reused", "indexed_roots": 1})
        with patch.dict(sys.modules, {"filegnos.ipc": None}):
            self.assertEqual(setup.existing_interpreter(), python)
        self.assertFalse(setup.managed_python().parent.exists())
        self.spawn.assert_not_called()

    def test_read_only_commands_can_reuse_a_prepared_environment_without_installing(self):
        with patch.dict(sys.modules, {"filegnos.ipc": None}):
            python = setup.managed_python()
            self.assertIsNone(setup.existing_interpreter())
            python.parent.mkdir(parents=True)
            python.touch()
            self.assertIsNone(setup.existing_interpreter())
            (python.parent.parent / "pyvenv.cfg").touch()
            self.assertEqual(setup.existing_interpreter(), python)
            with patch.object(sys, "executable", str(python)):
                self.assertIsNone(setup.existing_interpreter())
        self.run.assert_not_called()
        self.spawn.assert_not_called()

    def test_starts_a_new_session(self):
        self.assertEqual(setup.managed_python().parts[-2:], ("bin", "python"))
        self.assertEqual(setup.prepare()["service"], "started")
        self.assertTrue(self.spawn.call_args.kwargs["start_new_session"])

    def test_unusable_existing_endpoint_is_never_replaced(self):
        self.endpoint()
        for method, result, message in [("status", {"roots": None}, "root list"),
                                        ("status", {"roots": []}, "schema v1"),
                                        ("status", {"roots": [], "schema_version": 2}, "schema v1"),
                                        ("capabilities", {"api_version": 2}, "API v1"),
                                        ("capabilities", None, "Invalid Filegnos")]:
            with self.subTest(method=method):
                self.answers[method] = result
                with self.assertRaisesRegex(RuntimeError, message):
                    setup.prepare()
        self.spawn.assert_not_called()
        self.assertEqual(self.socket.read_bytes(), b"existing endpoint")

    def test_incompatible_index_requires_explicit_terminal_consent_before_any_writes(self):
        database = self.home / ".filegnos/index.sqlite"
        database.parent.mkdir()
        with closing(sqlite3.connect(database)) as db:
            db.execute("PRAGMA user_version=9")
        before = database.read_bytes()
        for tty, answer in ((False, "REINSTALL"), (True, ""), (True, "y"), (True, "no")):
            with self.subTest(tty=tty, answer=answer), patch("sys.stdin.isatty", return_value=tty), \
                    patch("builtins.input", return_value=answer) as read, redirect_stderr(io.StringIO()) as err, \
                    self.assertRaises(RuntimeError):
                setup.prepare(interactive=True)
            self.assertEqual(read.call_count, int(tty))
            if tty:
                self.assertIn("REINSTALL", err.getvalue())
                self.assertIn("index.sqlite-wal", err.getvalue())
                self.assertIn("index.sock.dgram", err.getvalue())
            self.assertEqual(database.read_bytes(), before)
            self.assertEqual(list(database.parent.iterdir()), [database])
            self.assertFalse(list(self.home.glob(".smoa-filegnos-backup-*")))
        self.run.assert_not_called()
        self.spawn.assert_not_called()

    def test_offline_schema_and_extractor_are_checked_before_starting_a_writer(self):
        database = self.home / ".filegnos/index.sqlite"
        database.parent.mkdir()
        with closing(sqlite3.connect(database)) as db:
            db.executescript("""
                PRAGMA user_version=1;
                CREATE TABLE roots(path TEXT);
                CREATE TABLE nodes(path TEXT);
                CREATE TABLE edges(source TEXT);
                CREATE TABLE settings(key TEXT, value TEXT);
                INSERT INTO settings VALUES ('extractor_version', 'unknown');
            """)
        with self.assertRaisesRegex(RuntimeError, "extractor version"):
            setup.prepare()
        self.spawn.assert_not_called()
        with closing(sqlite3.connect(database)) as db:
            db.execute("UPDATE settings SET value=?", (setup._EXTRACTOR_VERSION,))
            db.commit()
        self.assertEqual(setup.prepare()["service"], "started")
        self.spawn.assert_called_once()

    def test_an_unreported_datagram_endpoint_blocks_reuse(self):
        self.endpoint()
        extra = self.socket.with_suffix(".sock.dgram")
        extra.write_bytes(b"unknown endpoint")
        with self.assertRaisesRegex(RuntimeError, "datagram endpoint"):
            setup.prepare()
        self.assertEqual(extra.read_bytes(), b"unknown endpoint")
        self.spawn.assert_not_called()

    def test_reinstall_does_not_adopt_state_created_during_download(self):
        database = self.home / ".filegnos/index.sqlite"
        database.parent.mkdir()
        database.write_bytes(b"old index")

        def concurrent_install(*, fresh):
            self.assertTrue(fresh)
            database.write_bytes(b"concurrent index")
            return setup.managed_python(), True

        with patch("sys.stdin.isatty", return_value=True), patch("builtins.input", return_value="REINSTALL"), \
                patch.object(setup, "_client", side_effect=concurrent_install), redirect_stderr(io.StringIO()), \
                self.assertRaisesRegex(RuntimeError, "reappeared"):
            setup.prepare(interactive=True)
        backup, = self.home.glob(".smoa-filegnos-backup-*")
        self.assertEqual((backup / ".filegnos/index.sqlite").read_bytes(), b"old index")
        self.assertEqual(database.read_bytes(), b"concurrent index")
        self.spawn.assert_not_called()

    def test_recovery_archives_old_state_before_installing_pinned_client_even_with_a_system_client(self):
        database = self.home / ".filegnos/index.sqlite"
        database.parent.mkdir()
        database.write_bytes(b"unknown index")
        wal = database.with_name("index.sqlite-wal")
        wal.write_bytes(b"old WAL")
        python = setup.managed_python()
        python.parent.mkdir(parents=True)
        python.write_bytes(b"old interpreter")
        self.answers["status"]["roots"] = []
        with patch("sys.stdin.isatty", return_value=True), patch("builtins.input", return_value="REINSTALL"), \
                redirect_stderr(io.StringIO()) as err:
            result = setup.prepare(interactive=True)
        backup = Path(result["backup"])
        self.assertIn(str(backup), err.getvalue())
        self.assertEqual(result["python"], str(python))
        self.assertEqual((result["installed"], result["service"], result["indexed_roots"]), (True, "started", 0))
        for path, data in ((database, b"unknown index"), (wal, b"old WAL"), (python, b"old interpreter")):
            self.assertEqual((backup / path.relative_to(self.home)).read_bytes(), data)
        self.assertEqual(self.run.call_args_list[0].args[0][-2:], ["venv", str(python.parent.parent)])
        self.assertEqual(self.run.call_args_list[1].args[0][-1], setup._SOURCE)
        self.spawn.assert_called_once()

    def test_failed_reinstall_keeps_the_original_index_and_reports_the_backup(self):
        database = self.home / ".filegnos/index.sqlite"
        database.parent.mkdir()
        database.write_bytes(b"unrecognized")
        self.run.return_value = Mock(returncode=1)
        self.run.side_effect = None
        with patch("sys.stdin.isatty", return_value=True), patch("builtins.input", return_value="REINSTALL"), \
                redirect_stderr(io.StringIO()) as err, self.assertRaisesRegex(RuntimeError, "Could not create"):
            setup.prepare(interactive=True)
        backup, = self.home.glob(".smoa-filegnos-backup-*")
        self.assertIn(str(backup), err.getvalue())
        self.assertEqual((backup / ".filegnos/index.sqlite").read_bytes(), b"unrecognized")
        self.spawn.assert_not_called()

    def test_unexpected_venv_contents_are_preserved(self):
        self.clients.clear()
        root = setup.managed_python().parent.parent
        root.mkdir(parents=True)
        (root / "keep").touch()
        with self.assertRaisesRegex(RuntimeError, "Nothing was replaced"):
            setup.prepare()
        self.assertEqual(list(root.iterdir()), [root / "keep"])
        self.spawn.assert_not_called()

    def test_failed_install_and_client_timeout_do_not_start_a_service(self):
        self.run.side_effect = [Mock(returncode=1), Mock(returncode=0), Mock(returncode=1)]
        with self.assertRaisesRegex(RuntimeError, "PYTHONPATH"):
            setup.prepare()
        self.run.side_effect = subprocess.TimeoutExpired("python", 10)
        with self.assertRaisesRegex(RuntimeError, "timed out"):
            setup.prepare()
        self.spawn.assert_not_called()

    def test_readiness_wait_is_bounded_even_when_process_stays_alive(self):
        self.spawn.side_effect = None
        self.spawn.return_value.poll.return_value = None
        with patch.object(setup.time, "monotonic", side_effect=[100, 116]), \
                self.assertRaisesRegex(RuntimeError, "did not open"):
            setup.prepare()
        self.spawn.assert_called_once()

    def test_startup_retries_between_bind_and_listen(self):
        replies = [setup._Unavailable("not listening"), {"api_version": 1}, {"schema_version": 1, "roots": []}]
        with patch.object(setup, "_request", side_effect=replies), patch.object(setup.time, "sleep") as pause:
            self.assertEqual(setup.prepare()["service"], "started")
        pause.assert_called_once()
        self.spawn.assert_called_once()

    def test_recovery_prompt_prepares_before_checking_with_chosen_interpreter(self):
        text = setup.installation_prompt()
        commands = [json.loads(line) for line in text.splitlines() if line.startswith("[")]
        self.assertEqual([cmd[-1] for cmd in commands], ["filegnos-prepare", "filegnos-check"])
        self.assertIn('returned "python"', text)
        self.assertIn("Reuse the existing index", text)


@unittest.skipUnless(find_spec("filegnos"), "Install Filegnos to run the real bootstrap test")
class FilegnosBootstrapIntegrationTest(unittest.TestCase):
    def test_start_and_reuse_without_rescanning_or_enriching(self):
        import filegnos

        home = Path(self.enterContext(tempfile.TemporaryDirectory(dir="/tmp"))).resolve()
        self.enterContext(patch.dict(os.environ, {
            "HOME": str(home),
            "PYTHONPATH": str(Path(filegnos.__file__).resolve().parents[1]),
        }))
        self.assertEqual(Path.home(), home)
        # Fail before any installation attempt if the child cannot import the client.
        self.enterContext(patch.object(setup, "managed_python", side_effect=AssertionError))
        root = home / "Models"
        root.mkdir()
        (root / "pending.gguf").write_bytes(b"fixture")
        with filegnos.Index() as writer:
            writer.scan(root)
            before = writer.status()
        (root / "later.gguf").write_bytes(b"new")

        def stop(child):
            if child.poll() is None:
                child.send_signal(signal.SIGINT)
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait(timeout=5)

        start = setup._start

        def track(python):
            child = start(python)
            self.addCleanup(stop, child)
            return child

        with patch.object(setup, "_start", side_effect=track) as spawn:
            first = setup.prepare()
            self.assertEqual(first, {"python": sys.executable, "installed": False,
                                     "service": "started", "indexed_roots": 1})
            self.assertEqual(setup.prepare(), {**first, "service": "reused"})
        spawn.assert_called_once()
        with filegnos.Index(read_only=True) as reader:
            self.assertEqual(reader.status(), before)
