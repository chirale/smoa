"""Check the workflow and a real prompt read by the CLI in a simulated environment."""
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import demo
import method
import smoa
from test.test_smoa import FAKE, simulated_command


class MethodTest(unittest.TestCase):
    def test_quadrants(self):
        for cycle in "12":
            order = []
            for name in "IPM":
                for q in method.QUADRANTS[name]:
                    if not order or order[-1] != q:
                        order.append(q)
                method.validate(name+cycle, demo.REPORTS[name+cycle])
            self.assertEqual(order, ["III","II","I","IV"])

    def test_invalid_report(self):
        original = demo.REPORTS["I1"]
        for invalid in (
            original.replace("## Antithesis","## Synthesis"),
            original.replace("## Thesis","## Antithesis"),
            "## Thesis\n" + original[original.index("## Antithesis"):],
            "```md\n" + original + "\n```",
            original.split("## Findings")[0],
        ):
            with self.assertRaises(ValueError):
                method.validate("I1", invalid)

    def test_input(self):
        self.assertEqual(smoa.resolve_brief({"brief":"previous"}, "another prompt"), "another prompt")
        with patch("sys.stdin",io.StringIO("on\ntwo lines")):
            self.assertEqual(smoa.resolve_brief({},prompt_file="-"), "on\ntwo lines")
        with self.assertRaises(ValueError):
            smoa.resolve_brief({},prompt="  ")

    def test_cli_unattended(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp).resolve()
            work = home/"run"
            src = home/"src"
            src.mkdir()
            env = {"HOME": str(home), "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM":"1"}
            with patch.dict(os.environ,env):
                smoa.git(src,"init","-q")
                demo.seed(src)
                smoa.git(src,"add","mapper.py")
                smoa.git(src,"-c","user.name=Demo","-c","user.email=demo@localhost","commit","-qm","fixture")
                fake = home/"opencode"
                fake.write_text(FAKE.replace('== (phase in ("P2", "M2"))','== False'))
                fake.chmod(0o700)
                cfg = smoa.demo_config(home)
                cfg.pop("brief")
                cfg["repository"]=str(src)
                for key, profile in cfg["profiles"].items():
                    profile.update(opencode_bin=str(fake), opencode_model="stub/"+key)
                settings = home/"mac.json"
                settings.write_text(json.dumps(cfg))
                task = home/"personal prompt.md"
                task.write_text("Original request XYZ-019\nPreserve the value 0.")
                out = subprocess.run(simulated_command(smoa.ROOT/"smoa.py","run",settings,
                                      "--prompt-file",task,"--out",work),
                                     stdin=subprocess.DEVNULL, capture_output=True, timeout=45, text=True)
                self.assertEqual(out.returncode,0,out.stdout+out.stderr)
                self.assertEqual((work/"request.md").read_text(),task.read_text())
                events=[json.loads(line) for line in (work/"events.jsonl").read_text().splitlines()]
                self.assertEqual([x["phase"] for x in events if x["event"]=="completed"], list(smoa.PHASES))
                self.assertNotIn("human_review", [x["event"] for x in events])
                self.assertEqual([x["event"] for x in events].count("commit"),1)
                for phase in smoa.PHASES:
                    server=(work/(phase+".server.log")).read_text()
                    self.assertNotIn("completions",server)
                    model=smoa.DEFAULT[phase]
                    if model.startswith("U"):
                        self.assertIn("POST /api/inference/load", server)
                    if model.startswith("X"):
                        self.assertIn("POST /v1/models/"+model+"/load", server)


if __name__=="__main__":
    unittest.main()
