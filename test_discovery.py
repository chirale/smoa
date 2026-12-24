"""Profilo Mac fittizio, senza accesso a servizi, pesi o history personali."""
import argparse
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import discovery
import smoa


class DiscoveryTest(unittest.TestCase):
    def setUp(self):
        tree=tempfile.TemporaryDirectory()
        self.addCleanup(tree.cleanup)
        home=self.home=Path(tree.name).resolve()
        appdir=home/"bin"
        appdir.mkdir()
        self.repo=home/"progetto"
        self.cfg=home/"mac.json"
        self.report=home/"mac.discovery.json"
        env=patch.dict(os.environ,{"HOME":str(home),"PATH":str(appdir)},clear=True)
        env.start()
        self.addCleanup(env.stop)
        (self.repo/".git").mkdir(parents=True)
        (self.repo/"tests").mkdir()
        (self.repo/"tests/test_voci.py").touch()
        for exe in discovery.BIN.values():
            binary=appdir/exe
            binary.write_text("#!/bin/sh\nexit 33\n")
            binary.chmod(0o700)
        (home/"Modelli studio").mkdir()
        (home/"DS4/gguf").mkdir(parents=True)
        self.create_gguf("Modelli studio/Muse-Glimmer-1.5-Q4.gguf")
        self.create_gguf("Modelli studio/Qwen3-Coder-Next.gguf")
        self.create_gguf("DS4/gguf/Mistral-5-Nano-smallest.gguf")
        for model in ["Inkling-2-Mini-8bit","Gemma-4-4bit"]:
            folder=home/"MLX locali"/model
            folder.mkdir(parents=True)
            (folder/"config.json").write_text('{"model_type":"demo"}')
            (folder/"model.safetensors").write_bytes(b"fixture")
        (home/".zsh_history").write_text(
            ': 1800000001:0;unsloth studio -p 8888 --api-key chiave-riservata\n'
            'unsloth start opencode --model "$HOME/Modelli studio/Muse-Glimmer-1.5-Q4.gguf"\n'
            'unsloth start opencode --model "$HOME/Modelli studio/Qwen3-Coder-Next.gguf"\n'
            'omlx serve --model-dir "$HOME/MLX locali" --port=8122\n'
            'cd ~/DS4 && ./ds4-server -m gguf/Mistral-5-Nano-smallest.gguf --port 8118 --ctx 16384\n'
            'opencode run --model omlx/Gemma-4-4bit "frase-riservata"\n'
            'omlx serve --port=$(touch /tmp/mai-eseguito)\n')
        def provider(port,*ids):
            return {"settings":{"baseURL":f"http://127.0.0.1:{port}/v1","apiKey":"segreto-locale"},
                    "models":{k:{} for k in ids}}
        self.providers={
            "unsloth":provider(8888,"Muse-Glimmer-1.5-Q4","Qwen3-Coder-Next"),
            "ds4":provider(8118,"Mistral-5-Nano-smallest"),
            "omlx":provider(8123,"Inkling-2-Mini-8bit","Gemma-4-4bit"),
        }
        f=self.config=home/".config/opencode/opencode.jsonc"
        f.parent.mkdir(parents=True)
        self.update_config()

    def create_gguf(self,path):
        (self.home/path).write_bytes(b"GGUF"+bytes(256))

    def update_config(self):
        self.config.write_text("// configurazione locale\n"+json.dumps({"providers":self.providers}))

    def launch(self,*opts):
        p=argparse.ArgumentParser()
        discovery.add_command(p.add_subparsers())
        if "--no-history" not in opts:
            opts=(*opts, "--with-history")
        args=p.parse_args(["discover","--repo",str(self.repo),"--out",str(self.cfg),*map(str,opts)])
        with patch("subprocess.Popen",side_effect=AssertionError("Processo inatteso")), \
                patch("socket.socket",side_effect=AssertionError("Rete inattesa")), \
                contextlib.redirect_stdout(io.StringIO()) as buff:
            discovery.main(args)
        return buff.getvalue()

    def test_completa(self):
        stdout=self.launch()
        data=json.loads(self.cfg.read_text())
        info=json.loads(self.report.read_text())
        self.assertTrue(info["configured"],info["profiles"])
        self.assertEqual(len(info["models"]),5)
        self.assertEqual(data["sequence"],smoa.DEFAULT)
        self.assertEqual(self.cfg.stat().st_mode & 0o777,0o600)
        self.assertNotIn("CHANGE_",self.cfg.read_text())
        self.assertEqual(data["profiles"]["X_G4"]["port"],8123)
        self.assertEqual(info["profiles"]["X_G4"]["history_port"],8122)
        self.assertEqual(data["profiles"]["D_M5N"]["start"][-1],"16384")
        self.assertIn(str(self.home/"MLX locali"),data["profiles"]["X_I2M"]["start"])
        for value in ("segreto-locale","chiave-riservata","frase-riservata","mai-eseguito","--api-key"):
            self.assertNotIn(value,self.report.read_text()+self.cfg.read_text()+stdout)

    def test_ambiguo_esplicito(self):
        self.providers["omlx"]["models"]={"Inkling-2-Mini-8bit":{},"Gemma-4":{}}
        self.update_config()
        folder=self.home/"MLX locali/Gemma-4-8bit"
        folder.mkdir()
        (folder/"config.json").write_text("{}")
        (folder/"model.safetensors").write_bytes(b"demo")
        self.launch()
        self.assertFalse(json.loads(self.report.read_text())["configured"])
        self.assertIn("CHANGE_MLX_DIR_X_G4", self.cfg.read_text())
        self.launch("--out",self.home/"altro.json","--select",f"X_G4={folder}")
        self.assertTrue(json.loads((self.home/"altro.discovery.json").read_text())["configured"])

    def test_pesi_cancellati(self):
        (self.home/"DS4/gguf/Mistral-5-Nano-smallest.gguf").unlink()
        self.launch()
        self.assertFalse(json.loads(self.report.read_text())["configured"])
        self.assertIn("CHANGE_GGUF", self.cfg.read_text())

    def test_ignora_cronologia(self):
        info=json.loads(self.launch("--no-history","--inventory-only"))
        self.assertFalse(self.cfg.exists() or self.report.exists())
        self.assertFalse(info["matches_by_service"])
        self.assertFalse(info["models"])
        self.assertFalse(info["configured"])

    def test_non_sovrascrive(self):
        self.cfg.write_text("mia versione")
        with self.assertRaises(ValueError):
            self.launch()
        self.assertEqual(self.cfg.read_text(),"mia versione")
        self.assertFalse(self.report.exists())

    def test_porta_e_provider_v1(self):
        self.config.write_text(json.dumps({"provider":{"myserver":{
            "models":{"ink":{"id":"Inkling-2-Mini-8bit"}},
            "options":{"baseURL":"http://localhost:8122/v1"}}}}))
        self.launch()
        p=json.loads(self.cfg.read_text())["profiles"]["X_I2M"]
        self.assertEqual(p["model"],"Inkling-2-Mini-8bit")
        self.assertEqual(p["opencode_model"],"myserver/ink")


if __name__=="__main__":
    unittest.main()
