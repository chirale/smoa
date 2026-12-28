"""Use only temporary homes, applications and Filegnos checkpoints."""
from contextlib import nullcontext, redirect_stderr
from importlib.util import find_spec
import io
import os
from pathlib import Path
from types import SimpleNamespace
import sys
import tempfile
import unittest
from unittest.mock import patch

from filegnos_inventory import Filegnos
import setup_index


class DirectoryTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.tools = self.home / "tools"
        self.tools.mkdir()
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home), "PATH": str(self.tools)},
                                     clear=True))
        self.messages = self.enterContext(redirect_stderr(io.StringIO()))

    def test_only_specific_directories_and_named_commands_are_suggested(self):
        for folder in ("AI", ".omlx/models", ".ollama/models", ".cache/huggingface/hub",
                       ".opencode/bin", "private", ".local/bin"):
            (self.home / folder).mkdir(parents=True)
        (self.tools / "ds4-server").write_text("#!/bin/sh\nexit 91")
        (self.home / ".opencode/bin/opencode").touch()
        (self.home / ".local/bin/splash").touch()
        (self.home / "Models").symlink_to(self.home / "private", target_is_directory=True)
        with patch("os.scandir", side_effect=AssertionError), patch("subprocess.Popen", side_effect=AssertionError):
            paths = setup_index._plan(None, {}, [])
        self.assertCountEqual([p.relative_to(self.home).as_posix() for p in paths
                               if p.is_relative_to(self.home)],
                              ["AI", ".omlx/models", ".ollama/models", ".cache/huggingface/hub",
                               ".opencode/bin", "tools"])

    def test_no_proposals_or_consent_without_terminal(self):
        with patch.object(sys, "stdin", io.StringIO("y\n")), patch("setup_index.Filegnos") as client:
            self.assertEqual(setup_index.update(), [])
            self.assertEqual(sys.stdin.read(), "y\n")
            client.assert_not_called()

    def test_invalid_or_overbroad_scope_rejected_before_writing(self):
        alias = self.home / "link"
        alias.symlink_to(self.tools, target_is_directory=True)
        for path in (self.home, self.home.parent, Path("/"), alias, self.home / "missing"):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "--scan"):
                setup_index._plan(None, {}, [self.tools, path])

    def test_case_aliases_do_not_bypass_a_checkpoint_or_excluded_subtree(self):
        # Model case-insensitive lookup on Linux without relying on the
        # temporary volume's actual case sensitivity.
        root = self.home / "models"
        private = root / "private"
        alternate = self.home / "Models"
        for path in (private, alternate / "private", root / "Private" / "new"):
            path.mkdir(parents=True, exist_ok=True)
        roots = {str(root): {"path": str(root), "exclusions": {
            "paths": [str(private)], "mount_paths": []}}}
        with patch.object(Path, "samefile", return_value=True):
            for path in (alternate, alternate / "private", root / "Private", root / "Private/new"):
                with self.subTest(path=path), self.assertRaisesRegex(ValueError, "alternate spelling"):
                    setup_index._plan(None, roots, [path])
            with patch("setup_index._known", return_value=[alternate]):
                self.assertEqual(setup_index._plan(None, roots, []), {})
        with patch.object(Path, "samefile", return_value=False):
            self.assertEqual(list(setup_index._plan(None, roots, [alternate])), [alternate])

    def test_case_only_rename_below_an_approved_root_blocks_the_refresh(self):
        private = self.tools / "private"
        private.mkdir()
        roots = {str(self.tools): {"exclusions": {"paths": [], "mount_paths": [str(private)]}}}
        with patch("os.scandir", return_value=nullcontext([SimpleNamespace(name="Private")])) as listing:
            with self.assertRaisesRegex(ValueError, "spelling changed"):
                setup_index._check_exclusion_names(self.tools, roots)
            listing.assert_called_once_with(self.tools)


@unittest.skipUnless(find_spec("filegnos"), "Put Filegnos on PYTHONPATH to test indexing")
class IndexingTests(unittest.TestCase):
    def setUp(self):
        from filegnos import Index

        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home)}, clear=True))
        self.messages = self.enterContext(redirect_stderr(io.StringIO()))
        self.root = self.home / "AI"
        self.folder = self.root / "ds4 nano"
        self.folder.mkdir(parents=True)
        self.binary = self.folder / "ds4-server"
        self.binary.write_text("#!/bin/sh\nexit 99")
        self.binary.chmod(0o700)
        self.other = self.home / ".omlx/models"
        self.other.mkdir(parents=True)
        self.writer = self.enterContext(Index())
        self.reader = self.enterContext(Index(read_only=True))
        self.enterContext(patch("setup_index._known", return_value=[self.folder, self.root, self.other]))
        self.enterContext(patch("setup_index.Filegnos", return_value=Filegnos(self.request)))
        self.enterContext(patch("sys.stdin.isatty", return_value=True))
        self.answer = self.enterContext(patch("builtins.input", return_value="y"))

    def request(self, request):
        # Same read-only connection semantics as the server, no user socket.
        self.assertIn(request["method"], ("status", "get"))
        result = getattr(self.reader, request["method"])(**request["params"])
        return {"jsonrpc": "2.0", "id": request["id"], "result": result}

    def test_first_consent_then_reuse_and_refresh(self):
        self.answer.return_value = ""
        self.assertEqual(setup_index.update(), [])
        self.assertEqual(self.reader.status()["roots"], [])
        self.assertIn(str(self.other), self.messages.getvalue())
        self.answer.return_value = "sì"
        with patch("filegnos.Index.enrich", side_effect=AssertionError):
            self.assertCountEqual(setup_index.update(), [self.root, self.other])
        self.assertEqual(self.reader.get(self.binary)["semantic_status"], "pending")
        first = self.reader.status()["roots"]
        self.assertEqual(setup_index.update(), [])
        self.assertEqual(self.answer.call_count, 2)
        self.assertEqual(self.reader.status()["roots"], first)
        (self.other / "added").touch()
        # Ensure observable directory metadata changes on coarse filesystems.
        os.utime(self.other, (123456, 123456))
        self.assertEqual(setup_index.update(), [self.other])
        self.assertIsNotNone(self.reader.get(self.other / "added"))

    def test_explicit_scan_replaces_defaults_and_can_refresh_nested_changes(self):
        self.assertEqual(setup_index.update([self.root], started=True, interactive=False), [self.root])
        self.assertIsNone(self.reader.get(self.other))
        new = self.folder / "new.gguf"
        new.touch()
        self.assertEqual(setup_index.update([self.folder], interactive=False), [self.folder])
        self.assertIsNotNone(self.reader.get(new))
        self.answer.assert_not_called()

    def test_exclusions_preserved_and_subtree_never_widened_to_owner(self):
        private = self.root / "excluded"
        private.mkdir()
        self.writer.scan(self.root, exclude=[private])
        new = self.root / "new"
        new.mkdir()
        with patch("filegnos.Index.scan", side_effect=AssertionError):
            for path in (private, new):
                with self.subTest(path=path), self.assertRaisesRegex(ValueError, "scope"):
                    setup_index.update([path])
        setup_index.update([self.root])
        self.assertIsNone(self.reader.get(private))
        self.assertIsNotNone(self.reader.get(new))

    def test_empty_service_needs_a_known_database(self):
        with self.assertRaisesRegex(ValueError, "--filegnos-db"):
            setup_index.update([self.root], interactive=False)
        self.assertEqual(self.reader.status()["roots"], [])
        self.assertEqual(setup_index.update([self.root], database=self.writer.path, interactive=False),
                         [self.root])
        self.answer.assert_not_called()

    def test_explicit_custom_database_is_used_instead_of_default(self):
        from filegnos import Index

        database = self.home / "custom index.sqlite"
        with Index(database), Index(database, read_only=True) as service, \
                patch.object(self, "reader", service):
            setup_index.update([self.root], database=database, interactive=False)
            self.assertIsNotNone(service.get(self.binary))
            self.assertIsNone(self.writer.get(self.binary))
        self.answer.assert_not_called()

    def test_wrong_database_or_incompatible_extractor_never_opens_writer(self):
        from filegnos import Index

        self.writer.scan(self.root)
        missing = self.home / "missing.sqlite"
        with self.assertRaisesRegex(RuntimeError, "--filegnos-db"):
            setup_index.update([self.other], database=missing)
        self.assertFalse(missing.exists())
        with Index(self.home / "other.sqlite") as other:
            with self.assertRaisesRegex(RuntimeError, "checkpoints differ"):
                setup_index.update([self.other], database=other.path)
            self.assertEqual(other.status()["roots"], [])
        with self.writer.db:
            self.writer.db.execute("UPDATE settings SET value='unexpected' WHERE key='extractor_version'")
        with self.assertRaisesRegex(RuntimeError, "extractor"):
            setup_index.update([self.other])
        self.assertIsNone(self.reader.get(self.other))
        self.assertEqual(self.reader.db.execute(
            "SELECT value FROM settings WHERE key='extractor_version'").fetchone()[0], "unexpected")

    def test_directory_substituted_after_consent_is_rejected(self):
        def substitute():
            self.other.rename(self.home / "old")
            self.other.symlink_to(self.home, target_is_directory=True)
            return "yes"

        self.answer.side_effect = substitute
        with self.assertRaisesRegex(ValueError, "changed"):
            setup_index.update()
        self.assertEqual(self.reader.status()["roots"], [])
