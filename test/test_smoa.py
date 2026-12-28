"""Offline POSIX tests. From the SMoA directory, run python3 -B -m unittest -v."""

import contextlib
import io
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from unittest.mock import DEFAULT, patch

import demo
from test.fixtures.filegnos import FIXTURES
import opencode_client
import smoa


def simulated_command(script, *args):
    """Run the actual CLI with simulated Filegnos and hardware checks in this child."""
    code = (
        "import sys, runpy; from pathlib import Path; "
        "sys.path.insert(0,str(Path(sys.argv[1]).resolve().parent)); "
        f"sys.path.insert(0, {str(FIXTURES)!r}); "
        "import metal; metal.require_host=lambda: None; "
        "metal.verify=lambda *a, **k: {'backend':'metal','verified':True,'source':'test'}; "
        "sys.argv=sys.argv[1:]; runpy.run_path(sys.argv[0],run_name='__main__')"
    )
    return [sys.executable, "-B", "-c", code, str(script), *map(str, args)]


FAKE = r'''#!/usr/bin/env python3
"""Controlled CLI. Applies only the two changes to the temporary copy."""
import json
from pathlib import Path
import sys

args = sys.argv[1:]
def option(key):
    return args[args.index(key)+1]

assert args[0] == "run" and "--standalone" in args
phase = option("--title").split("-")[-1]
assert option("--agent") == ("build" if phase.startswith("M") else "plan")
assert option("--model").startswith("stub/") and option("--format") == "json"
prompt = args[-1]
assert "Original request XYZ-019" in prompt
assert ("Test human note" in prompt) == (phase in ("P2", "M2"))
if phase.startswith("P"):
    assert f"Document-I{phase[1:]}-Findings" in prompt
if phase.startswith("M"):
    assert f"Document-P{phase[1:]}-Design synthesis" in prompt
if phase == "I2":
    assert "Document-P1-" not in prompt
    assert "M1.checks" in prompt and "FAIL CSV" in prompt
    assert "diff --git a/mapper.py b/mapper.py" in prompt
    assert "+    return " in prompt and "duration is not None" in prompt
if phase.startswith("M"):
    path = Path("mapper.py")
    path.write_text(path.read_text().replace("if duration else", "if duration is not None else", 1))
headings = {
    "I": ["Thesis", "Antithesis", "Findings", "Open questions"],
    "P": ["Critical review", "Design synthesis", "Checks"],
    "M": ["Actions", "Result"],
}
for heading in headings[phase[0]]:
    delta = f"## {heading}\n\nDocument-{phase}-{heading}\n\n"
    print(json.dumps({"sessionID": phase, "type":"text", "part":{"text":delta}}))
print(json.dumps({"sessionID": phase, "type":"step_finish"}))
'''


class SMoATest(unittest.TestCase):
    def setUp(self):
        verified = patch("metal.verify", return_value={"backend":"metal","verified":True,"source":"test"})
        verified.start()
        self.addCleanup(verified.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.out = self.root / "run"
        self.out.mkdir()
        # Git does not use the host machine's global configuration or hooks.
        env = patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": os.devnull,
                                     "GIT_CONFIG_NOSYSTEM": "1", "PYTHONDONTWRITEBYTECODE": "1"})
        env.start()
        self.addCleanup(env.stop)

    def launch(self, cfg, mode="demo"):
        with contextlib.redirect_stdout(io.StringIO()):
            smoa.run(cfg, self.out, mode)

    def events(self):
        return [json.loads(row) for row in (self.out / "events.jsonl").read_text().splitlines()]

    def assert_released(self, cfg):
        for p in cfg["profiles"].values():
            self.assertFalse(smoa.occupied(p["port"]))

    def assert_complete(self, cfg):
        rows = self.events()
        self.assertEqual(rows[-1]["event"], "finished")
        phases = ("I1", "P1", "M1", "I2", "P2", "M2")
        actual = [(r["phase"], r["event"]) for r in rows if r["event"] in ("start", "ready", "stopped")]
        self.assertEqual(actual, [(p, e) for p in phases for e in ("start", "ready", "stopped")])
        self.assertEqual([r["phase"] for r in rows if r["event"] == "completed"], list(phases))
        for phase in phases:
            self.assertTrue(smoa.report_path(self.out,phase).read_text().strip())
        m1 = (self.out / "M1.checks").read_text()
        m2 = (self.out / "M2.checks").read_text()
        self.assertIn("FAIL CSV · zero", m1)
        self.assertEqual((m1.count("OK "), m1.count("FAIL ")), (5, 1))
        self.assertEqual((m2.count("OK "), m2.count("FAIL ")), (6, 0))
        self.assert_released(cfg)

    def test_demo_two_cycles(self):
        cfg = smoa.demo_config(self.out)
        with patch("builtins.input", side_effect=AssertionError("Demo requested user input")):
            self.launch(cfg)
        self.assert_complete(cfg)

    def failure(self, fault, exc):
        cfg = smoa.demo_config(self.out, fault)
        with self.assertRaises(exc):
            self.launch(cfg)
        rows = self.events()
        self.assertEqual(rows[-1]["event"], "blocked")
        self.assertEqual([r["phase"] for r in rows if r["event"] == "start"], ["I1", "P1"])
        self.assertEqual([r["phase"] for r in rows if r["event"] == "stopped"], ["I1", "P1"])
        self.assertFalse(smoa.report_path(self.out,"P1").exists())
        self.assert_released(cfg)

    def test_wrong_model(self):
        self.failure("wrong", RuntimeError)

    def test_loading_timeout(self):
        self.failure("never", TimeoutError)

    def test_port_occupied(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            sock.listen()
            cfg = smoa.demo_config(self.out)
            cfg["profiles"][cfg["sequence"]["I1"]]["port"] = sock.getsockname()[1]
            with self.assertRaisesRegex(RuntimeError, "port"):
                self.launch(cfg)
            self.assertEqual([r["event"] for r in self.events()], ["blocked"])
            self.assertTrue(smoa.occupied(sock.getsockname()[1]))

    def test_run_with_simulated_cli(self):
        source = self.root / "source"
        source.mkdir()
        smoa.git(source, "init", "-q")
        demo.seed(source)
        smoa.git(source, "add", "mapper.py")
        smoa.git(source, "-c", "user.name=Test", "-c", "user.email=test@localhost",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "Example")
        binary = self.root / "simulated cli"
        binary.write_text(FAKE)
        binary.chmod(0o700)
        cfg = smoa.demo_config(self.out)
        cfg["repository"] = str(source)
        cfg["brief"] += " Original request XYZ-019"
        cfg["review_second"] = True
        for key, profile in cfg["profiles"].items():
            profile.update(opencode_bin=str(binary), opencode_model="stub/" + key)

        def check_pause(*_):
            self.assert_released(cfg)
            rows = self.events()
            for event in ("start", "stopped"):
                self.assertEqual([r["phase"] for r in rows if r["event"] == event],
                                 ["I1", "P1", "M1", "I2"])
            self.assertIn("Document-I2-Findings", smoa.report_path(self.out, "I2").read_text())
            return DEFAULT

        with patch("builtins.input", return_value="Test human note") as ask:
            ask.side_effect = check_pause
            self.launch(cfg, "run")
            ask.assert_called_once()
        self.assert_complete(cfg)
        self.assertEqual((source / "mapper.py").read_text(), demo.INITIAL)
        self.assertFalse(smoa.git(self.out / "repo", "remote").strip())

    def test_probe_without_agents(self):
        cfg = smoa.demo_config(self.out)
        del cfg["checks"]
        self.launch(cfg, "probe")
        rows = self.events()
        self.assertEqual(len([r for r in rows if r["event"] == "stopped"]), 6)
        self.assertFalse((self.out / "repo").exists())
        self.assertFalse(any(r["event"] == "artifact" for r in rows))
        self.assert_released(cfg)

    def test_no_third_cycle(self):
        import sys
        cfg = smoa.demo_config(self.out)
        cfg["checks"].append([sys.executable, "-c", "raise SystemExit(1)"])
        with self.assertRaisesRegex(RuntimeError, "Final"):
            self.launch(cfg)
        rows = self.events()
        self.assertEqual(rows[-1]["event"],"blocked")
        self.assertEqual(len([r for r in rows if r["event"] == "start"]),6)
        self.assertFalse(any(r["event"] == "commit" for r in rows))
        self.assert_released(cfg)

    def test_invalid_ndjson(self):
        for line in ["", "{}", "sensitive data", '{"type":"text","part":null}',
                     '{"type":"error","error":"sensitive data"}']:
            with self.subTest(line=line), self.assertRaises(ValueError) as err:
                opencode_client.parse(line)
            self.assertNotIn("sensitive data", str(err.exception))


if __name__ == "__main__":
    unittest.main()
