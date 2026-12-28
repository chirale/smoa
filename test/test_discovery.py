"""Synthetic local profile, without access to personal services, weights or history."""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import discovery
from test.fixtures.filegnos import fake_filegnos as fake_index
import smoa


class DiscoveryTest(unittest.TestCase):
    def setUp(self, *, fake_filegnos=True):
        self.enterContext(patch("credential_store.read", return_value=None))
        tree=tempfile.TemporaryDirectory()
        self.addCleanup(tree.cleanup)
        home=self.home=Path(tree.name).resolve()
        appdir=home/"bin"
        appdir.mkdir()
        self.repo=home/"project"
        self.cfg=home/"mac.json"
        self.report=home/"mac.discovery.json"
        env=patch.dict(os.environ,{"HOME":str(home),"PATH":str(appdir)},clear=True)
        env.start()
        self.addCleanup(env.stop)
        if fake_filegnos:
            self.enterContext(fake_index())
        (self.repo/".git").mkdir(parents=True)
        (self.repo/"tests").mkdir()
        (self.repo/"tests/test_entries.py").touch()
        for exe in discovery.BIN.values():
            binary=appdir/exe
            binary.write_text("#!/bin/sh\nexit 33\n")
            binary.chmod(0o700)
        (home/"Studio models").mkdir()
        (home/"DS4/gguf").mkdir(parents=True)
        self.create_gguf("Studio models/Muse-Glimmer-1.5-Q4.gguf")
        self.create_gguf("DS4/gguf/Qwen4-35B-A3B-Q4_K-Routed-BF16.gguf")
        self.create_gguf("DS4/gguf/Mistral-5-Nano-smallest.gguf")
        for model in ["Inkling-2-Mini-8bit","Gemma-4-4bit"]:
            folder=home/"Local MLX"/model
            folder.mkdir(parents=True)
            (folder/"config.json").write_text('{"model_type":"demo"}')
            (folder/"model.safetensors").write_bytes(b"fixture")
        (home/".zsh_history").write_text(
            ': 1800000001:0;unsloth studio -p 8888 --api-key private-key\n'
            'unsloth start opencode --model "$HOME/Studio models/Muse-Glimmer-1.5-Q4.gguf"\n'
            'omlx serve --model-dir "$HOME/Local MLX" --port=8122\n'
            'cd ~/DS4 && ./ds4-server -m gguf/Mistral-5-Nano-smallest.gguf --port 8118 --ctx 16384\n'
            'opencode run --model omlx/Gemma-4-4bit "private-phrase"\n'
            'omlx serve --port=$(touch /tmp/never-executed)\n')
        def provider(port,*ids):
            return {"settings":{"baseURL":f"http://127.0.0.1:{port}/v1","apiKey":"local-secret"},
                    "models":{k:{} for k in ids}}
        self.providers={
            "unsloth":provider(8888,"Muse-Glimmer-1.5-Q4"),
            "ds4":provider(8118,"Mistral-5-Nano-smallest","Qwen4-35B-A3B-Q4_K-Routed-BF16"),
            "omlx":provider(8123,"Inkling-2-Mini-8bit","Gemma-4-4bit"),
        }
        f=self.config=home/".config/opencode/opencode.jsonc"
        f.parent.mkdir(parents=True)
        self.update_config()

    def create_gguf(self,path):
        (self.home/path).write_bytes(b"GGUF"+bytes(256))

    def update_config(self):
        self.config.write_text("// local configuration\n"+json.dumps({"providers":self.providers}))

    def launch(self,*opts):
        p=argparse.ArgumentParser()
        discovery.add_command(p.add_subparsers())
        if "--no-history" not in opts:
            opts=(*opts, "--with-history")
        args=p.parse_args(["discover","--repo",str(self.repo),"--out",str(self.cfg),*map(str,opts)])
        with patch("subprocess.Popen",side_effect=AssertionError("Unexpected process")), \
                patch("socket.socket",side_effect=AssertionError("Unexpected network access")), \
                contextlib.redirect_stdout(io.StringIO()) as buff:
            discovery.main(args)
        return buff.getvalue()

    def test_complete(self):
        stdout=self.launch()
        data=json.loads(self.cfg.read_text())
        info=json.loads(self.report.read_text())
        self.assertTrue(info["configured"],info["profiles"])
        self.assertEqual(len(info["models"]),5)
        self.assertEqual(data["sequence"],smoa.DEFAULT)
        self.assertEqual(data["cycles"],2)
        self.assertEqual(data["platform"],"macos-apple-silicon")
        self.assertEqual(data["backend"],"metal")
        self.assertTrue(all(p["backend"] == "metal" for p in data["profiles"].values()))
        self.assertFalse(info["backend_verified"])
        self.assertEqual(self.cfg.stat().st_mode & 0o777,0o600)
        self.assertNotIn("CHANGE_",self.cfg.read_text())
        self.assertNotIn("X_G4",data["profiles"])
        self.assertEqual(data["profiles"]["X_I2M"]["port"],8123)
        self.assertEqual(info["profiles"]["X_I2M"]["history_port"],8122)
        self.assertEqual(data["profiles"]["D_M5N"]["start"][-1],"16384")
        self.assertIn(str(self.home/"Local MLX"),data["profiles"]["X_I2M"]["start"])
        for value in ("local-secret","private-key","private-phrase","never-executed","--api-key"):
            self.assertNotIn(value,self.report.read_text()+self.cfg.read_text()+stdout)

    def test_explicit_ambiguity_resolution(self):
        self.providers["omlx"]["models"]={"Inkling-2-Mini":{},"Gemma-4-4bit":{}}
        self.update_config()
        folder=self.home/"Local MLX/Inkling-2-Mini-4bit"
        folder.mkdir()
        (folder/"config.json").write_text("{}")
        (folder/"model.safetensors").write_bytes(b"demo")
        self.launch()
        self.assertFalse(json.loads(self.report.read_text())["configured"])
        self.assertIn("CHANGE_MLX_DIR_X_I2M", self.cfg.read_text())
        self.launch("--out",self.home/"other.json","--select",f"X_I2M={folder}")
        self.assertTrue(json.loads((self.home/"other.discovery.json").read_text())["configured"])

    def test_export_discovered_profiles_as_json_and_offline_html(self):
        self.launch()
        html = self.home / "card.html"
        result = subprocess.run([sys.executable, "-B", str(smoa.ROOT / "smoa.py"), "launcher-check",
                                 self.cfg, "--json", "--html", html], cwd=self.repo,
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        card = json.loads(result.stdout)
        document = html.read_text()
        self.assertIn("X_I2M", [profile["alias"] for profile in card["profiles"]])
        self.assertIn("Inkling-2-Mini-8bit", document)
        self.assertIn(card["captured_at"], document)
        self.assertNotIn("local-secret", document + result.stdout + result.stderr)
