"""The index describes candidates. SMoA checks each current file and launch binding."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import engine_inventory
from filegnos_inventory import Filegnos, FilegnosError, IndexCoverageError
import filegnos_setup


class EngineDiscoveryTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.methods = ["search", "engines"]
        self.generation = 1
        self.excluded = self.root / "private"
        self.rows = []
        self.calls = []
        self.client = Filegnos(request=self.request)

    def program(self, name, engine="dwarfstar", role="server", mode=0o700):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\nexit 33\n")
        path.chmod(mode)
        info = path.stat()
        row = dict(engine=engine, role=role, kind="file", path=str(path), root=str(self.root),
                   size=info.st_size, dev=str(info.st_dev), ino=str(info.st_ino),
                   mtime_ns=info.st_mtime_ns, ctime_ns=info.st_ctime_ns)
        self.rows.append(row)
        return path

    def request(self, message):
        method, params = message["method"], message["params"]
        self.calls.append((method, params))
        reply = dict(jsonrpc="2.0", id=message["id"])
        if method == "capabilities":
            result = dict(api_version=1, methods=self.methods)
        elif method == "status":
            result = dict(roots=[dict(path=str(self.root), complete=True, generation=self.generation,
                                      scanned_ns=1, exclusions=dict(paths=[str(self.excluded)], mount_paths=[]))])
        elif method == "engines":
            self.assertIn("engines", self.methods)
            self.assertEqual(set(params), {"offset", "limit"})
            start, limit = params["offset"], params["limit"]
            if len(self.rows) > 32 and limit > 16:
                return dict(reply, error=dict(code=-32001))
            result = self.rows[start:start + limit]
        elif method == "search":
            self.assertNotIn("engines", self.methods, "capable servers must not use legacy queries")
            result = [r for r in self.rows if params["query"] in r["path"]
                      and params["category"] == r["category"]]
        else:
            self.fail(method)
        return dict(reply, result=result)

    def scan(self, **kwargs):
        with self.client.snapshot():
            return engine_inventory.scan(self.client, **kwargs)

    def test_one_engine_query_new_families_visible_but_only_approved_bindings_selectable(self):
        self.program("ds4-server")
        self.program("ds4", role="cli")
        self.program("opencode", "opencode", "client")
        self.program("future-command", "future-runtime")
        self.program("unknown/ds4-server", "unknown")
        self.program("wrong-role/ds4-server", role="agent")
        self.program("fake", "unsloth")
        self.program("disabled/unsloth", "unsloth", mode=0o600)
        self.program("private/ds4-server")
        stale = self.program("moved/ds4-server")
        stale.rename(stale.with_name("new"))
        rows = self.scan()
        self.assertEqual([method for method, _ in self.calls], ["capabilities", "status", "engines", "status"])
        self.assertEqual(len(rows), 8)
        self.assertIn("future-runtime", {r["engine"] for r in rows})
        self.assertEqual({r["path"] for r in rows if r["selectable"]},
                         {str(self.root / "ds4-server"), str(self.root / "opencode")})

    def test_pagination_retries_same_offset_and_checks_scope_before_access(self):
        for i in range(35):
            self.program(f"{i:02}/ds4-server")
        with patch.object(self.client, "current_file", wraps=self.client.current_file) as check:
            rows = self.scan(roots=[self.root / "34"])
        self.assertEqual([r["path"] for r in rows], [str(self.root / "34/ds4-server")])
        self.assertEqual(check.call_count, 1)
        self.assertEqual([(p["offset"], p["limit"]) for m, p in self.calls if m == "engines"],
                         [(0, 32), (0, 16), (16, 16), (32, 16)])

    def test_legacy_service_returns_generic_programs_to_filegnos_adapter(self):
        self.methods = ["search"]
        self.program("ds4-server")
        self.program("ds4/unsloth", "unsloth")
        self.program("ds4/not-a-command")
        self.program("opencode", "opencode", "client")
        self.program("oMLX.app/Contents/MacOS/omlx", "omlx", "gui")
        for r in self.rows:
            r.pop("engine")
            r.pop("role")
            # A v1 service may observe generic GUI rows from a newer writer.
            r["category"] = "program"
        rows = self.scan()
        self.assertEqual(len(rows), 4)
        self.assertEqual({r["engine"] for r in rows if r["selectable"]}, {"unsloth", "dwarfstar", "opencode"})
        self.assertEqual(next(r for r in rows if r["engine"] == "omlx")["role"], "gui")

    def test_bad_rows_and_mixed_checkpoints_do_not_trigger_fallback(self):
        self.program("ds4-server")
        with self.assertRaises(IndexCoverageError):
            with self.client.snapshot():
                engine_inventory.scan(self.client)
                self.generation += 1
        for bad in ({"path": "../ds4-server"}, {"path": "/elsewhere/ds4-server"},
                    {"kind": "directory"}, {"role": []}, {"engine": "bad\nname"}):
            with self.subTest(bad=bad), patch.dict(self.rows[0], bad), self.assertRaises(FilegnosError):
                self.scan()
        self.assertFalse(any(m == "search" for m, _ in self.calls))

    def test_changed_ancestor_link_is_rejected(self):
        program = self.program("bin/ds4-server")
        actual = self.root / "real-bin"
        program.parent.rename(actual)
        program.parent.symlink_to(actual, target_is_directory=True)
        with patch.object(self.client, "current_file", side_effect=AssertionError("followed the symlink")):
            self.assertEqual(self.scan(), [])

    def test_distribution_integrity_is_checked_before_creating_an_environment(self):
        self.assertTrue(filegnos_setup.verified_wheel().is_file())
        broken = self.root / "broken.whl"
        broken.write_bytes(b"bad")
        with patch.object(filegnos_setup, "_WHEEL", broken), \
                patch.object(filegnos_setup, "managed_python", return_value=self.root / "venv/bin/python"), \
                patch.object(filegnos_setup, "_run", side_effect=AssertionError("started an installer")), \
                self.assertRaisesRegex(RuntimeError, "integrity"):
            filegnos_setup._client(fresh=True)
