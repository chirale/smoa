"""Run the demo with a failing final check and with an extra review cycle."""
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import method

if os.name == "posix":
    import smoa


@unittest.skipUnless(os.name == "posix", "Requires POSIX process groups")
class CycleRunTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name).resolve()
        env = patch.dict(os.environ, {"HOME": str(self.out), "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
                                     "PYTHONDONTWRITEBYTECODE": "1"})
        env.start()
        self.addCleanup(env.stop)

    def run_demo(self, cfg):
        with contextlib.redirect_stdout(io.StringIO()):
            smoa.run(cfg, self.out, "demo")

    def status(self):
        return json.loads((self.out/"status.json").read_text())

    def test_one_cycle_failure_blocks_commit(self):
        cfg = smoa.demo_config(self.out)
        cfg["cycles"] = 1
        with self.assertRaisesRegex(RuntimeError, "Final checks failed"):
            self.run_demo(cfg)
        self.assertEqual(self.status()["state"], "blocked")
        self.assertNotIn("commit", self.status())
        self.assertFalse((self.out/"cycle-2").exists())

    def test_three_cycles_finish_and_preserve_source(self):
        cfg = smoa.demo_config(self.out)
        cfg["cycles"] = 3
        self.run_demo(cfg)
        self.assertEqual(self.status()["completed"], list(method.phases(3)))
        self.assertEqual(self.status()["cycles"], 3)
        self.assertEqual((self.out/"M2.diff").read_text(), (self.out/"M3.diff").read_text())
        self.assertEqual((self.out/"M3.checks").read_text().count("OK "), 6)
        self.assertIn("commit", self.status())


if __name__ == "__main__":
    unittest.main()
