"""Configurazioni inventate. Nessun servizio, scansione di rete o modello."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from local_providers import config_files, read


def provider(url, **models):
    return {"settings": {"baseURL": url}, "models": models}


class LocalProvidersTest(unittest.TestCase):
    def setUp(self):
        tree = tempfile.TemporaryDirectory()
        self.addCleanup(tree.cleanup)
        self.home = Path(tree.name)
        self.repo = self.home / "repo"
        self.repo.mkdir()
        self.files = []

    def config(self, contents, name=None):
        path = self.home / (name or f"cfg-{len(self.files)}.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(contents if isinstance(contents, str) else json.dumps(contents))
        self.files.append(path)
        return path

    def test_percorsi(self):
        user = self.config({}, ".config/opencode/opencode.json")
        xdg = self.config({}, "xdg/opencode/opencode.jsonc")
        custom = self.config({}, "special.json")
        repo = self.config({}, "repo/opencode.json")
        dot = self.config({}, "repo/.opencode/opencode.jsonc")
        def candidates():
            return [p for p in config_files(self.home, self.repo) if p.is_relative_to(self.home)]
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(candidates(), [user, repo, dot])
            os.environ["OPENCODE_CONFIG"] = str(custom)
            os.environ["XDG_CONFIG_HOME"] = str(self.home / "xdg")
            self.assertEqual(candidates(), [xdg, custom, repo, dot])

    def test_due_formati_e_jsonc(self):
        self.config(r'''{
          // Commento
          "provider": {
            "unsloth-local": {
              "options": {"baseURL": "http://127.0.0.1:8888/v1", "apiKey":"primo-segreto"},
              "models": {"a": {"name": "A,} \"/* //", "id":"a-gguf"},}, /* fine */
            },
          },
        }''')
        self.config({"providers":{
            "l": {**provider("http://[::1]:8100/v1", nano={}), "name": "Dwarf Star"},
            "omlx": {**provider("http://localhost:8000/v1", mini={"modelID":"mlx-community/m:1"}),
                     "headers":{"Authorization":"Bearer altro-segreto"}},
            "x": provider("http://127.0.0.1:8021/v1", nuovo={})}})
        self.assertEqual(read(self.files), [
            dict(provider="l", port=8100, model="nano", server_id="nano", engine="dwarfstar"),
            dict(provider="omlx", port=8000, model="mini", server_id="mlx-community/m:1", engine="omlx"),
            dict(provider="unsloth-local", port=8888, model="a", server_id="a-gguf", engine="unsloth"),
            dict(provider="x", port=8021, model="nuovo", server_id="nuovo", engine=None),
        ])

    def test_esclusioni(self):
        invalid = ["http://localhost.example:8100/", "http://192.168.1.1:8030", "http://0.0.0.0:8100",
                   "http://user:password@localhost:8100", "http://localhost:8100/v1?api_key=segreto",
                   "http://localhost:8100#token", "http://localhost:65536/v1", "http://[::2]:8123",
                   "http://localhost:${PORT}", "http://127.0.0.1:1234/{env:TOKEN}", "ftp://localhost:8010"]
        profiles = {f"x{i}":provider(url, m={}) for i,url in enumerate(invalid)}
        profiles["omlx"] = provider("http://localhost:8123",
                                   embedding={"type":"embedding"}, inactive={"disabled":True},
                                   raw={"modelID":"{env:TOKEN}"}, secret={"modelID":"sk-abcdef"},
                                   remote={"settings":{"baseURL":"https://cloud.example:443/v1"}})
        self.config({"providers":profiles})
        with patch.dict(os.environ, {"PORT":"8100","TOKEN":"dont-use-me"}), \
             patch("socket.getaddrinfo", side_effect=AssertionError("DNS imprevisto")):
            self.assertEqual(read(self.files), [])

    def test_override(self):
        self.config({"providers":{
            "ds4":provider("http://localhost:8100/v1", a={"modelID":"nano"}),
            "omlx":provider("http://localhost:8000/v1", b={}),
            "unsloth":provider("http://localhost:8888/v1", c={})}})
        self.config({"providers":{
            "ds4":provider("http://localhost:8123/v1", a={"name":"Nano"}),
            "omlx":provider("https://example.com/v1")},
            "disabled_providers":["unsloth"]})
        self.assertEqual(read(self.files), [dict(provider="ds4", port=8123, model="a",
                                                server_id="nano", engine="dwarfstar")])

    def test_override_illeggibile(self):
        self.config({"providers":{"omlx":provider("http://localhost:8000/v1", b={})}})
        self.config('{"providers": /*')
        self.assertEqual(read(self.files), [])


if __name__ == "__main__":
    unittest.main()
