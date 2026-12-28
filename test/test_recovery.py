"""Offline POSIX recovery tests with real subprocesses and a private Git clone."""

import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

if os.name == "posix":
    import smoa
    from test.test_smoa import FAKE


FAULTS = r'''
def fail(name, message, **data):
    error = {"name": name, "data": dict(data, message=message)}
    print(json.dumps({"type": "error", "sessionID": phase, "error": error}), flush=True)
    sys.exit(1)

path = Path("mapper.py")
if scenario == "recover":
    if phase == "P1" and option("--model") == "stub/D_M5N":
        fail("APIError", "Request failed with status 503", statusCode=503, isRetryable=True)
    if phase == "M2" and "# partial M2 work" not in path.read_text():
        assert option("--model") == "stub/D_Q4"
        path.write_text(path.read_text() + "\n# partial M2 work\n")
        fail("ContextOverflowError", "Maximum context length exceeded")
elif scenario == "write" and phase == "I1":
    path.write_text("# unexpected write\n")
    fail("APIError", "Request failed with status 503", statusCode=503, isRetryable=True)
elif scenario == "idle" and phase == "I1":
    import time
    attempts = Path(__file__).with_suffix(".attempts")
    with attempts.open("a") as log:
        log.write("x")
    if len(attempts.read_text()) <= 2:
        for _ in range(20):
            print(json.dumps({"type": "retry", "sessionID": phase}), flush=True)
            time.sleep(0.1)
'''


@unittest.skipUnless(os.name == "posix", "Requires POSIX process groups")
class RecoveryTest(unittest.TestCase):
    def setUp(self):
        verified = patch("metal.verify", return_value={"backend":"metal","verified":True,"source":"test"})
        verified.start()
        self.addCleanup(verified.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.out = root / "run"
        self.out.mkdir()
        env = patch.dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                         PYTHONDONTWRITEBYTECODE="1")
        env.start()
        self.addCleanup(env.stop)
        self.source, self.base = smoa.provision({}, root, simulation=True)
        self.binary = root / "fake-opencode"
        self.cfg = smoa.demo_config(self.out)
        self.cfg.update(repository=str(self.source), max_retries=1,
                        fallbacks={"P1": "U_MG15"}, agent_timeout=5)
        self.cfg["brief"] += " Original request XYZ-019"
        for alias, profile in self.cfg["profiles"].items():
            profile.update(opencode_bin=str(self.binary), opencode_model="stub/" + alias)

    def exercise(self, scenario, error=None):
        marker = "prompt = args[-1]"
        unattended = FAKE.replace('== (phase in ("P2", "M2"))', '== False')
        self.binary.write_text(unattended.replace(marker, f"{marker}\nscenario = {scenario!r}\n" + FAULTS))
        self.binary.chmod(0o700)
        expected = self.assertRaises(error) if error else contextlib.nullcontext()
        with contextlib.redirect_stdout(io.StringIO()), expected, \
                patch("builtins.input", side_effect=AssertionError("Unattended run requested input")), \
                patch("thermal.read_state", return_value="nominal"):
            smoa.run(self.cfg, self.out, "run")
        rows = [json.loads(line) for line in (self.out / "events.jsonl").read_text().splitlines()]
        status = json.loads((self.out / "status.json").read_text())
        self.assertEqual(status["state"], "blocked" if error else "completed")
        self.assertEqual(rows[-1]["event"], "blocked" if error else "finished")
        self.assertEqual(smoa.git(self.source, "rev-parse", "HEAD").strip(), self.base)
        self.assertFalse(smoa.git(self.source, "status", "--porcelain"))
        for profile in self.cfg["profiles"].values():
            self.assertFalse(smoa.occupied(profile["port"]))
        starts = [(r["phase"], r["alias"]) for r in rows if r["event"] == "start"]
        self.assertEqual(starts, [(r["phase"], r["alias"]) for r in rows if r["event"] == "stopped"])
        retries = [(r["phase"], r["reason"]) for r in rows if r["event"] == "retry"]
        return starts, retries

    def test_planner_fallback_and_maker_context_recovery(self):
        starts, retries = self.exercise("recover")
        self.assertEqual(retries, [("P1", "request_error"), ("M2", "context_limit")])
        self.assertEqual(starts, [("I1", "U_MG15"), ("P1", "D_M5N"), ("P1", "U_MG15"),
                                  ("M1", "X_I2M"), ("I2", "D_M5N"), ("P2", "U_MG15"),
                                  ("M2", "D_Q4"), ("M2", "D_Q4")])
        result = smoa.git(self.out / "repo", "show", "HEAD:mapper.py")
        self.assertEqual(result.count("# partial M2 work"), 1)
        self.assertEqual(result.count("if duration is not None else"), 2)

    def test_read_only_write_blocks_even_after_retryable_error(self):
        starts, retries = self.exercise("write", RuntimeError)
        self.assertEqual(starts, [("I1", "U_MG15")])
        self.assertEqual(retries, [])

    def test_retry_notifications_do_not_count_as_progress(self):
        self.cfg["idle_timeout"] = 0.5
        starts, retries = self.exercise("idle", (TimeoutError, RuntimeError))
        self.assertEqual(starts, [("I1", "U_MG15")] * 2)
        self.assertEqual(retries, [("I1", "idle_timeout")])

    def test_check_cannot_rewrite_an_untracked_file(self):
        extra = self.source / "new.py"
        extra.write_text("before")
        self.cfg["checks"] = [[sys.executable, "-c", "from pathlib import Path; Path('new.py').write_text('after')"]]
        with self.assertRaisesRegex(RuntimeError, "tests modified"):
            smoa.check_stage(self.cfg,self.source,self.out,"M2",self.base,Mock())
        self.assertIn("new.py",(self.out/"M2.untracked").read_text())

    def test_check_cannot_commit_even_an_empty_change(self):
        self.cfg["checks"] = [["git","-c","user.name=Test","-c","user.email=test@localhost",
                               "commit","--allow-empty","-qm","unexpected"]]
        with self.assertRaisesRegex(RuntimeError, "HEAD changed"):
            smoa.check_stage(self.cfg,self.source,self.out,"M2",self.base,Mock())

    def test_empty_session_is_recoverable(self):
        profile = self.cfg["profiles"]["U_MG15"]
        server = Mock()
        server.poll.return_value = None
        with patch("smoa.job", return_value=(0,'{"type":"step_finish"}')), \
                self.assertRaisesRegex(smoa.supervision.Retryable,"incomplete_report"):
            smoa.agent_result(self.cfg,self.source,profile,"I1","prompt",self.out/"log",
                              server,None,Mock(),False)

    def test_timed_out_check_reaches_the_second_investigation(self):
        def timeout(argv, repo, seconds, log):
            log.touch()
            raise TimeoutError
        with patch("smoa.job",side_effect=timeout):
            smoa.check_stage(self.cfg,self.source,self.out,"M1",self.base,Mock())
            prompt, _ = smoa.request(self.out,"I2",self.cfg["brief"])
            self.assertIn("Check exceeded test_timeout",prompt)
            with self.assertRaisesRegex(RuntimeError,"Final checks failed"):
                smoa.check_stage(self.cfg,self.source,self.out,"M2",self.base,Mock())


if __name__ == "__main__":
    unittest.main()
