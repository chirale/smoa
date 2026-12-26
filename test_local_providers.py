"""Synthetic configurations. No services, network scans or models."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from local_providers import config_files, credential_reference, read, resolve_credential


def provider(url, **models):
    return {"settings": {"baseURL": url}, "models": models}


class LocalProvidersTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("credential_store.read", return_value=None))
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

    def test_paths(self):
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

    def test_two_formats_and_jsonc(self):
        self.config(r'''{
          // Comment
          "provider": {
            "unsloth-local": {
              "options": {"baseURL": "http://127.0.0.1:8888/v1", "apiKey":"first-secret"},
              "models": {"a": {"name": "A,} \"/* //", "id":"a-gguf"},}, /* end */
            },
          },
        }''')
        self.config({"providers":{
            "l": {**provider("http://[::1]:8100/v1", nano={}), "name": "Dwarf Star"},
            "omlx": {**provider("http://localhost:8000/v1", mini={"modelID":"mlx-community/m:1"}),
                     "headers":{"Authorization":"Bearer other-secret"}},
            "x": provider("http://127.0.0.1:8021/v1", new={})}})
        self.assertEqual(read(self.files), [
            dict(provider="l", port=8100, model="nano", server_id="nano", engine="dwarfstar"),
            dict(provider="omlx", port=8000, model="mini", server_id="mlx-community/m:1", engine="omlx"),
            dict(provider="unsloth-local", port=8888, model="a", server_id="a-gguf", engine="unsloth"),
            dict(provider="x", port=8021, model="new", server_id="new", engine=None),
        ])

    def test_exclusions(self):
        invalid = ["http://localhost.example:8100/", "http://192.168.1.1:8030", "http://0.0.0.0:8100",
                   "http://user:password@localhost:8100", "http://localhost:8100/v1?api_key=secret",
                   "http://localhost:8100#token", "http://localhost:65536/v1", "http://[::2]:8123",
                   "http://localhost:${PORT}", "http://127.0.0.1:1234/{env:TOKEN}", "ftp://localhost:8010"]
        profiles = {f"x{i}":provider(url, m={}) for i,url in enumerate(invalid)}
        profiles["omlx"] = provider("http://localhost:8123",
                                   embedding={"type":"embedding"}, inactive={"disabled":True},
                                   raw={"modelID":"{env:TOKEN}"}, secret={"modelID":"sk-abcdef"},
                                   remote={"settings":{"baseURL":"https://cloud.example:443/v1"}})
        self.config({"providers":profiles})
        with patch.dict(os.environ, {"PORT":"8100","TOKEN":"dont-use-me"}), \
             patch("socket.getaddrinfo", side_effect=AssertionError("Unexpected DNS lookup")):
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

    def test_unreadable_override(self):
        self.config({"providers":{"omlx":provider("http://localhost:8000/v1", b={})}})
        self.config('{"providers": /*')
        self.assertEqual(read(self.files), [])

    def test_credentials_are_referenced_and_reread_without_inventory_leaks(self):
        path = self.config({"provider": {"omlx": {
            "options": {"baseURL": "http://localhost:8123/v1", "apiKey": "first-private-key"},
            "models": {"coder": {}}}}})
        route = read(self.files, compatible_only=True)[0]
        reference = credential_reference(self.files, route)
        self.assertEqual(reference, dict(files=[str(path.absolute())], provider="omlx", model="coder", port=8123))
        self.assertNotIn("first-private-key", json.dumps([reference, route]))
        self.assertEqual(resolve_credential(reference), "first-private-key")
        path.write_text(path.read_text().replace("first-private-key", "rotated-private-key"))
        self.assertEqual(resolve_credential(reference), "rotated-private-key")

    def test_credentials_follow_provider_and_model_overrides(self):
        self.config({"providers": {"omlx": {
            "settings": {"baseURL": "http://localhost:8123/v1", "apiKey": "provider-private"},
            "models": {"coder": {"settings": {"apiKey": "model-private"}}, "review": {}}}}})
        self.config({"providers": {"omlx": {"settings": {"apiKey": "overridden-private"}}}})
        routes = read(self.files, compatible_only=True)
        keys = {route["model"]: resolve_credential(credential_reference(self.files, route)) for route in routes}
        self.assertEqual(keys, {"coder": "model-private", "review": "overridden-private"})
        self.assertNotIn("private", json.dumps(routes))

    def test_env_reference_requires_only_the_declared_variable(self):
        self.config({"provider": {"omlx": {
            "options": {"baseURL": "http://localhost:8123/v1", "apiKey": "{env:LOCAL_MODEL_KEY}"},
            "models": {"coder": {}}}}})
        reference = credential_reference(self.files, read(self.files)[0])
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValueError, "LOCAL_MODEL_KEY"):
                resolve_credential(reference)
            os.environ["LOCAL_MODEL_KEY"] = "environment-private"
            self.assertEqual(resolve_credential(reference), "environment-private")
            self.assertNotIn("environment-private", json.dumps(reference))

    def test_file_reference_resolves_against_defining_config(self):
        folder = self.home / "nested"
        folder.mkdir()
        (folder / "key.txt").write_text("file-private\n")
        self.config({"providers": {"omlx": {
            "settings": {"baseURL": "http://localhost:8123/v1", "apiKey": "{file:./key.txt}"},
            "models": {"coder": {}}}}}, "nested/opencode.json")
        self.config({"providers": {"omlx": {"models": {"coder": {"name": "Friendly"}}}}})
        reference = credential_reference(self.files, read(self.files)[0])
        self.assertEqual(resolve_credential(reference), "file-private")
        (folder / "key.txt").unlink()
        with self.assertRaisesRegex(ValueError, "credential file is unavailable"):
            resolve_credential(reference)

    def test_credentials_are_not_used_after_route_changes_or_disabling(self):
        original = {"provider": {"omlx": {
            "options": {"baseURL": "http://localhost:8123/v1", "apiKey": "never-echo-private"},
            "models": {"coder": {}}}}}
        path = self.config(original)
        reference = credential_reference(self.files, read(self.files)[0])
        for endpoint in ("http://localhost:8124/v1", "https://cloud.example:443/v1"):
            modified = json.loads(json.dumps(original))
            modified["provider"]["omlx"]["options"]["baseURL"] = endpoint
            path.write_text(json.dumps(modified))
            with self.assertRaisesRegex(ValueError, "matching local route") as error:
                resolve_credential(reference)
            self.assertNotIn("never-echo-private", str(error.exception))
        original["disabled_providers"] = ["omlx"]
        path.write_text(json.dumps(original))
        with self.assertRaisesRegex(ValueError, "matching local route"):
            resolve_credential(reference)

    def test_invalid_missing_and_header_unsafe_credentials(self):
        raw = {"provider": {"omlx": {"options": {"baseURL": "http://localhost:8123/v1"},
                                      "models": {"coder": {}}}}}
        path = self.config(raw)
        route = read(self.files)[0]
        self.assertIsNone(credential_reference(self.files, route))
        for key in (None, {}, "", "{unsupported:private}", "private\nheader"):
            raw["provider"]["omlx"]["options"]["apiKey"] = key
            path.write_text(json.dumps(raw))
            self.assertIsNone(credential_reference(self.files, route))
        raw["provider"]["omlx"]["options"]["apiKey"] = "{env:LOCAL_MODEL_KEY}"
        path.write_text(json.dumps(raw))
        reference = credential_reference(self.files, route)
        for key in ("private\nheader", "private\u2603"):
            with patch.dict(os.environ, {"LOCAL_MODEL_KEY": key}):
                with self.assertRaisesRegex(ValueError, "empty or invalid") as error:
                    resolve_credential(reference)
                self.assertNotIn(key, str(error.exception))
        path.write_text('{"provider": "never-echo-private')
        with self.assertRaisesRegex(ValueError, "matching local route") as error:
            resolve_credential(reference)
        self.assertNotIn("never-echo-private", str(error.exception))


if __name__ == "__main__":
    unittest.main()
