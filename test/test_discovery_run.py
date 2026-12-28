"""From the generated file to the second Build. All services and the CLI are simulated."""

import json
import os
from pathlib import Path
import shlex
import subprocess as sp
import sys
import tempfile
import unittest
from unittest.mock import patch

import demo
import smoa
from test.test_smoa import FAKE, simulated_command


# Actual ports and launch parameters must come from the generated configuration.
SERVER = '''#!/usr/bin/env python3
from pathlib import Path
import sys
import os
sys.path.insert(0, {module_dir!r})
import demo
home=Path.home()
a=sys.argv
role=Path(a[0]).name
state=home/"simulated-index"
idx=int(state.read_text()) if state.exists() else 0
expected=["unsloth","ds4-server","omlx","ds4-server","unsloth","ds4-server"]
assert role==expected[idx]
state.write_text(str(idx+1))
alias=["U_MG15","D_M5N","X_I2M","D_M5N","U_MG15","D_Q4"][idx]
if role=="unsloth":
    assert a[1]=="studio" and a[a.index("-H")+1]=="127.0.0.1"
    port=int(a[a.index("-p")+1])
else:
    port=int(a[a.index("--port")+1])
    if role=="omlx":
        assert a[1]=="serve" and "--headless" in a
        assert (Path(a[a.index("--model-dir")+1])/alias/"config.json").exists()
    if role=="ds4-server":
        assert Path(a[a.index("-m")+1]).stem==alias and a[a.index("--ctx")+1]=="8192"
demo.server(port,alias,home/"slot.lock","ok")
'''


class IntegrationTest(unittest.TestCase):
    def test_from_discovery_to_six_sessions(self):
        self.run_flow(False)

    def test_installed_no_history_to_six_sessions(self):
        self.run_flow(True)

    def run_flow(self, installed):
        with tempfile.TemporaryDirectory() as root:
            home=Path(root).resolve()
            work=home/"run"
            bins=home/"bin"
            src=home/"project"
            for p in (src,bins,home/".config/opencode",home/"DS4",home/"weights"):
                p.mkdir(parents=True)
            env={"HOME":str(home),"PATH":str(bins)+os.pathsep+os.environ["PATH"],
                 "GIT_CONFIG_GLOBAL":os.devnull,"GIT_CONFIG_NOSYSTEM":"1",
                 "PYTHONDONTWRITEBYTECODE":"1","UNSLOTH_API_KEY":"fake","OMLX_API_KEY":"fake"}
            with patch.dict(os.environ,env,clear=True):
                smoa.git(src,"init","-q")
                demo.seed(src)
                smoa.git(src,"add","mapper.py")
                smoa.git(src,"-c","user.name=Demo","-c","user.email=demo@localhost","commit","-qm","fixture")
                fake = FAKE.replace('== (phase in ("P2", "M2"))','== False').replace(
                    'option("--model").startswith("stub/")','"/" in option("--model")')
                for name in ("unsloth","ds4-server","omlx","opencode"):
                    f=bins/name
                    f.write_text(fake if name=="opencode" else SERVER.format(module_dir=str(smoa.ROOT)))
                    f.chmod(0o700)
                providers={}
                for alias,profile in smoa.demo_config(home)["profiles"].items():
                    engine=profile["engine"]
                    provider=providers.setdefault(engine,{"settings":{"baseURL":
                        f"http://127.0.0.1:{profile['port']}/v1"},"models":{}})
                    provider["models"][alias]={}
                    if engine=="omlx":
                        model=home/"MLX"/alias
                        model.mkdir(parents=True)
                        (model/"config.json").write_text("{}")
                        (model/"model.safetensors").write_bytes(b"fixture")
                    else:
                        folder=home/("DS4" if engine=="dwarfstar" else "weights")
                        (folder/(alias+".gguf")).write_bytes(b"GGUF"+bytes(256))
                (home/".config/opencode/opencode.json").write_text(json.dumps({"providers":providers}))
                (home/".zsh_history").write_text(
                    "unsloth start opencode --model ~/weights/U_MG15.gguf\n"
                    "cd ~/DS4 && ./ds4-server -m D_M5N.gguf --ctx 8192\n"
                    "cd ~/DS4 && ./ds4-server -m D_Q4.gguf --ctx 8192\n"
                    "omlx serve --model-dir ~/MLX\n")
                def invoke(*args):
                    proc=sp.run(simulated_command(smoa.ROOT/"smoa.py",*args),
                                cwd=home,timeout=45,stdin=sp.DEVNULL,text=True,capture_output=True)
                    self.assertEqual(proc.returncode,0,proc.stdout+proc.stderr)
                if installed:
                    storage=home/"Models"
                    storage.mkdir()
                    (home/"weights").rename(storage/"weights")
                    (home/"DS4").rename(storage/"DS4")
                    os.environ["OMLX_MODEL_DIR"]=str(home/"MLX")
                    invoke("install", "--inventory-only", "--no-scan")
                    # This simulation needs the example's preassigned six roles.
                    # Automatic setup deliberately leaves role selection to calibration.
                    cfg=home/".config/smoa/mac.json"
                    invoke("discover", "--no-history", "--no-home-search", "--repo", str(src),
                           "--check", shlex.join(smoa.DEMO+["check"]), "--out", str(cfg))
                else:
                    invoke("discover","--with-history","--repo",str(src),
                           "--check",shlex.join(smoa.DEMO+["check"]))
                    cfg=home/"mac.json"
                self.assertFalse((home/"simulated-index").exists())
                before=cfg.read_bytes()
                report=json.loads(cfg.with_name("mac.discovery.json").read_text())
                self.assertTrue(report["configured"],report)
                if installed:
                    self.assertEqual(report["history_files"],0)
                    installed_script=home/".local/share/smoa"/smoa.installer.VERSION/"smoa.py"
                    proc=sp.run(simulated_command(installed_script,"run","--prompt","Original request XYZ-019",
                                 "--out",work),cwd=home,timeout=45,stdin=sp.DEVNULL,
                                 text=True,capture_output=True)
                    self.assertEqual(proc.returncode,0,proc.stdout+proc.stderr)
                else:
                    invoke("run","mac.json","--prompt","Original request XYZ-019","--out",str(work))
                self.assertEqual(cfg.read_bytes(),before)
                self.assertEqual((home/"simulated-index").read_text(),"6")
                self.assertEqual((work/"M2.checks").read_text().count("OK "),6)
                self.assertEqual((src/"mapper.py").read_text(),demo.INITIAL)
                self.assertTrue((work/"cycle-2/maker.md").exists())
