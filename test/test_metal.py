"""Offline Metal attestations reject configuration-only claims."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import metal


class MetalTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.log = Path(tmp.name) / "server.log"
        self.log.write_text("Metal available; using CPU\n")

    def test_host_gate(self):
        with patch("metal.platform.system", return_value="Linux"), patch("metal.platform.machine", return_value="arm64"):
            with self.assertRaises(RuntimeError):
                metal.require_host()
        with patch("metal.platform.system", return_value="Darwin"), patch("metal.platform.machine", return_value="arm64"):
            metal.require_host()

    def test_configuration_does_not_prove_runtime(self):
        p = {"engine": "omlx", "backend": "metal", "model": "x"}
        self.assertFalse(metal.verify(p, self.log, strict=False)["verified"])
        with self.assertRaises(metal.BackendUnverified):
            metal.verify(p, self.log)
        for args in (["server", "--cpu"], ["server", "--backend", "cuda"], ["server", "--backend=rocm"]):
            with self.assertRaises(ValueError):
                metal.validate_profile(dict(p, start=args))

    def test_dwarfstar_selected_backend_not_support_message(self):
        p = {"engine": "dwarfstar"}
        self.log.write_text("ds4-server: context buffers 123 MiB (ctx=8192, backend=metal, prefill_chunk=100)\n")
        self.assertTrue(metal.verify(p, self.log)["verified"])
        with self.log.open("a") as fp:
            fp.write("ds4-server: context buffers 123 MiB (ctx=8192, backend=cpu, prefill_chunk=100)\n")
        self.assertEqual(metal.verify(p, self.log, strict=False)["backend"], "cpu")
        with self.assertRaises(metal.BackendUnverified):
            metal.verify(p, self.log)

    def test_studio_requires_model_buffers_and_positive_offload(self):
        p = {"engine": "unsloth"}
        self.log.write_text("llama_model_load: Metal model buffer size = 123.00 MiB\noffloaded 0/32 layers to GPU\n")
        self.assertFalse(metal.verify(p, self.log, strict=False)["verified"])
        with self.log.open("a") as fp:
            fp.write("llama_model_load: offloaded 20/32 layers to GPU\n")
        result = metal.verify(p, self.log)
        self.assertEqual(result["offloaded_layers"], 20)

    def test_only_exact_model_runtime_metadata(self):
        p = {"engine": "omlx", "model": "x"}
        api = Mock(return_value={"data": [{"id": "other", "backend": "metal"}]})
        with self.assertRaises(metal.BackendUnverified):
            metal.verify(p, self.log, api=api)
        api.return_value = {"data": [{"id": "x", "loaded": True, "backend": "metal"}]}
        self.assertTrue(metal.verify(p, self.log, api=api)["verified"])
        for loaded in ({}, {"loaded": False}, {"loaded": 1}):
            api.return_value = {"data": [{"id": "x", "backend": "metal", **loaded}]}
            with self.assertRaises(metal.BackendUnverified):
                metal.verify(p, self.log, api=api)
        api.return_value = {"data": [{"id": "x", "loaded": True, "backend": "metal", "device": "cpu"}]}
        with self.assertRaises(metal.BackendUnverified):
            metal.verify(p, self.log, api=api)


if __name__ == "__main__":
    unittest.main()
