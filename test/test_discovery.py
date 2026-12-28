"""Synthetic local profile, without access to personal services, weights or history."""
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
        self.assertIn("Verify the profiles with probe.", stdout)
        self.assertNotIn("Use benchmark", stdout)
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

    def test_explicit_non_catalog_model_binding(self):
        weights=self.home/"DS4/gguf/Local-Coder-Q5.gguf"
        self.create_gguf("DS4/gguf/Local-Coder-Q5.gguf")
        self.providers["ds4"]["models"]["local-coder"]={"modelID":"custom-model-id"}
        self.update_config()
        self.launch("--select",f"D_Q4={weights}","--route","D_Q4=ds4/local-coder")
        data=json.loads(self.cfg.read_text())
        info=json.loads(self.report.read_text())
        self.assertTrue(info["configured"],info)
        self.assertEqual(info["profiles"]["D_Q4"]["match"],"manual")
        self.assertEqual(data["profiles"]["D_Q4"]["model"],"custom-model-id")
        self.assertIn(str(weights),data["profiles"]["D_Q4"]["start"])
        self.assertTrue(any(row["path"] == str(weights) for row in info["models"]))

    def test_custom_profiles_replace_all_example_requirements(self):
        weights=self.home/"DS4/gguf/Local-Coder-Q5.gguf"
        self.create_gguf("DS4/gguf/Local-Coder-Q5.gguf")
        self.providers={"ds4":{"settings":{"baseURL":"http://127.0.0.1:8118/v1"},
                               "models":{"my-model":{"modelID":"Local-Coder-Q5"}}}}
        self.update_config()
        template=self.home/"my-profiles.json"
        template.write_text(json.dumps({
            "profiles":{"local_candidate":{"engine":"dwarfstar"}},
            "sequence":{phase:"local_candidate" for phase in smoa.DEFAULT},
        }))
        self.launch("--config",template,"--select",f"local_candidate={weights}",
                    "--route","local_candidate=ds4/my-model")
        data=json.loads(self.cfg.read_text())
        info=json.loads(self.report.read_text())
        self.assertTrue(info["configured"],info)
        self.assertEqual(set(data["profiles"]),{"local_candidate"})
        self.assertEqual(data["profiles"]["local_candidate"]["model"],"Local-Coder-Q5")
        self.assertEqual(set(data["sequence"].values()),{"local_candidate"})
        self.assertEqual(data["fallbacks"],{})
        self.assertEqual(info["required_env"],[])

    def test_custom_template_rejects_unknown_role_profile(self):
        template=self.home/"invalid.json"
        template.write_text(json.dumps({
            "profiles":{"mine":{"engine":"dwarfstar"}},"sequence":{"I1":"D_M5N"}}))
        with self.assertRaisesRegex(ValueError,"unknown profile"):
            self.launch("--config",template)

    def test_candidate_template_can_defer_role_selection_until_after_calibration(self):
        weights=self.home/"DS4/gguf/Local-Coder-Q5.gguf"
        self.create_gguf("DS4/gguf/Local-Coder-Q5.gguf")
        self.providers["ds4"]["models"]["my-model"]={"modelID":"Local-Coder-Q5"}
        self.update_config()
        template=self.home/"candidates.json"
        template.write_text(json.dumps({"profiles":{"local_candidate":{"engine":"dwarfstar"}}}))
        stdout=self.launch("--config",template,"--select",f"local_candidate={weights}",
                           "--route","local_candidate=ds4/my-model")
        data=json.loads(self.cfg.read_text())
        info=json.loads(self.report.read_text())
        self.assertTrue(info["configured"],info)
        self.assertFalse(info["roles_assigned"])
        self.assertIn("Use benchmark", stdout)
        self.assertIn("confirm their roles before using probe or run.", stdout)
        self.assertNotIn("Verify the profiles with probe.", stdout)
        self.assertEqual(data["sequence"],{})
        self.assertEqual(data["fallbacks"],{})
        self.assertEqual(set(data["profiles"]),{"local_candidate"})
        self.assertEqual(data["profiles"]["local_candidate"]["model"],"Local-Coder-Q5")

    def test_deleted_weights(self):
        (self.home/"DS4/gguf/Mistral-5-Nano-smallest.gguf").unlink()
        self.launch()
        self.assertFalse(json.loads(self.report.read_text())["configured"])
        self.assertIn("CHANGE_GGUF", self.cfg.read_text())

    def test_ignores_history(self):
        info=json.loads(self.launch("--no-history","--inventory-only"))
        self.assertFalse(self.cfg.exists() or self.report.exists())
        self.assertFalse(info["matches_by_service"])
        self.assertFalse(info["models"])
        self.assertFalse(info["configured"])

    def test_absolute_history_executable_outside_path(self):
        (self.home / "bin/omlx").unlink()
        exe = self.home / "custom env/bin/omlx"
        exe.parent.mkdir(parents=True)
        exe.write_text("#!/bin/sh\nexit 33\n")
        exe.chmod(0o700)
        with (self.home / ".zsh_history").open("a") as history:
            history.write(f'"{exe}" serve --model-dir "{self.home}/Local MLX"\n')
        self.launch()
        cfg = json.loads(self.cfg.read_text())
        report = json.loads(self.report.read_text())
        self.assertEqual(report["binaries"]["omlx"], str(exe))
        self.assertEqual(cfg["profiles"]["X_I2M"]["start"][0], str(exe))

    def test_uv_project_environment_is_found_without_running_uv(self):
        (self.home / "bin/omlx").unlink()
        project = self.home / "inference project"
        exe = project / ".venv/bin/omlx"
        exe.parent.mkdir(parents=True)
        exe.write_text("#!/bin/sh\nexit 33\n")
        exe.chmod(0o700)
        with (self.home / ".zsh_history").open("a") as history:
            history.write(f'uv run --project "{project}" omlx serve --model-dir "{self.home}/Local MLX"\n')
        report = json.loads(self.launch("--inventory-only"))
        self.assertEqual(report["binaries"]["omlx"], str(exe))

    def test_history_binary_requires_consent_and_unique_executable(self):
        (self.home / "bin/omlx").unlink()
        paths = []
        for folder in ("env-one", "env-two"):
            exe = self.home / folder / "omlx"
            exe.parent.mkdir()
            exe.write_text("#!/bin/sh\nexit 33\n")
            exe.chmod(0o700)
            paths.append(str(exe))
            with (self.home / ".zsh_history").open("a") as history:
                history.write(f'"{exe}" serve\n')
        report = json.loads(self.launch("--no-history", "--inventory-only"))
        self.assertIsNone(report["binaries"]["omlx"])
        self.assertFalse(report["binary_hints"])
        report = json.loads(self.launch("--inventory-only"))
        self.assertIsNone(report["binaries"]["omlx"])
        self.assertEqual(report["binary_hints"]["omlx"], sorted(paths))
        report = json.loads(self.launch("--inventory-only", "--bin", f"omlx={paths[1]}"))
        self.assertEqual(report["binaries"]["omlx"], paths[1])

    def test_explicit_history_path_does_not_infer_a_different_uv_executable(self):
        project = self.home / "uv project"
        inferred = project / ".venv/bin/omlx"
        inferred.parent.mkdir(parents=True)
        inferred.write_text("#!/bin/sh\nexit 33\n")
        inferred.chmod(0o700)
        explicit = self.home / "bin/omlx"
        hints = [{"engine": "omlx", "exe": str(explicit), "runner": "uv-run",
                  "project": str(project)}]
        self.assertEqual(discovery.binary_candidates("omlx", hints), [str(explicit)])
        # A caller's current PATH takes precedence over a historical environment.
        hints[0]["exe"] = str(inferred)
        self.assertEqual(discovery.binary("omlx", self.home, {}, hints), str(explicit))

    def test_does_not_overwrite(self):
        self.cfg.write_text("my version")
        with self.assertRaises(ValueError):
            self.launch()
        self.assertEqual(self.cfg.read_text(),"my version")
        self.assertFalse(self.report.exists())

    def test_port_and_v1_provider(self):
        self.config.write_text(json.dumps({"provider":{"myserver":{
            "models":{"ink":{"id":"Inkling-2-Mini-8bit"}},
            "options":{"baseURL":"http://localhost:8122/v1"}}}}))
        self.launch()
        p=json.loads(self.cfg.read_text())["profiles"]["X_I2M"]
        self.assertEqual(p["model"],"Inkling-2-Mini-8bit")
        self.assertEqual(p["opencode_model"],"myserver/ink")


if __name__=="__main__":
    unittest.main()
