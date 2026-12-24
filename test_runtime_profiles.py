"""Verifica offline degli adattatori di gestione. Nessun accesso a servizi o modelli."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from runtime_profiles import prepare, verify_residency


def remaining():
    return 17


def state(loaded=False, loading=False, *others):
    return {"models": [{"id": "test/model", "loaded": loaded, "is_loading": loading}, *others]}


class RuntimeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name).resolve() / "model.gguf"
        self.path.touch()
        self.u = dict(engine="unsloth", key_env="DEMO_KEY", studio_model_path=str(self.path))
        self.x = dict(engine="omlx", model="test/model", omlx_check_residency=True)

    def test_inattivi(self):
        api = Mock()
        for p in ({"engine": "omlx"}, {"engine": "unsloth"}, {"engine": "dwarfstar"},
                  dict(self.u, engine="omlx"), dict(self.x, engine="unsloth")):
            prepare(p, api, remaining)
            self.assertFalse(verify_residency(p, api, remaining, True))
        api.assert_not_called()

    @patch("runtime_profiles.time.sleep")
    def test_avvio_a_freddo_studio(self, sleep):
        api = Mock(side_effect=[
            ConnectionRefusedError(), {}, {"active_model": None},
            {"status": "loaded", "model": self.path.name},
            {"active_model": self.path.name, "model_identifier": str(self.path)}
        ])
        prepare(self.u, api, remaining)
        sleep.assert_called_once()
        self.assertEqual([c.args[1] for c in api.call_args_list],
                         ["/api/health", "/api/health", "/api/inference/status",
                          "/api/inference/load", "/api/inference/status"])
        self.assertEqual(api.call_args_list[3].args[2:], (17, {"model_path": str(self.path)}))

    def test_profilo_studio_richiede_chiave_e_percorso(self):
        api = Mock()
        for p in (dict(self.u, key_env=""), dict(self.u, studio_model_path="model.gguf"),
                  dict(self.u, studio_model_path=str(self.path) + ".missing")):
            with self.assertRaises(ValueError):
                prepare(p, api, remaining)
        api.assert_not_called()

    def test_studio_rifiuta_ambiguita_e_non_ricarica(self):
        for status in ({}, {"model_identifier": False}, {"active_model": self.path.name},
                       {"model_identifier": str(self.path) + ".other"}):
            api = Mock(side_effect=[{}, status])
            with self.assertRaises(RuntimeError):
                prepare(self.u, api, remaining)
            self.assertEqual(api.call_count, 2)
        api = Mock(side_effect=[{}, {"model_identifier": str(self.path)}])
        prepare(self.u, api, remaining)
        self.assertEqual(api.call_count, 2)

    def test_studio_rifiuta_caricamento_fallito_o_non_verificato(self):
        for body in ({}, {"error": "errore differito"},
                     {"status": "failed", "model": "x"}, {"status": "loaded", "model": "x"}):
            api = Mock(side_effect=[{}, {"active_model": None}, body, {"active_model": None}])
            with self.assertRaises(RuntimeError):
                prepare(self.u, api, remaining)

    def test_studio_non_ripete_post(self):
        api = Mock(side_effect=[{}, {"active_model": None}, TimeoutError()])
        with self.assertRaises(TimeoutError):
            prepare(self.u, api, remaining)
        self.assertEqual(api.call_count, 3)

    @patch("runtime_profiles.time.sleep")
    def test_omlx_prima_e_dopo(self, sleep):
        api = Mock(side_effect=[state(), state(False, True), state(True)])
        self.assertFalse(verify_residency(self.x, api, remaining, False))
        self.assertTrue(verify_residency(self.x, api, remaining, True))
        sleep.assert_called_once()
        self.assertTrue(all(c.args == (self.x, "/v1/models/status", 3)
                            for c in api.call_args_list))

    def test_omlx_rifiuta_altro_modello_e_stato_incompleto(self):
        for other in ({"id": "altro", "loaded": True, "is_loading": False},
                      {"id": "altro", "loaded": False, "is_loading": True},
                      {"id": "altro", "loaded": False},
                      {"id": "altro", "loaded": 0, "is_loading": False},
                      {"id": "test/model", "loaded": False, "is_loading": False}):
            with self.assertRaises(RuntimeError):
                verify_residency(self.x, Mock(return_value=state(False, False, other)),
                                 remaining, False)
        for data in ({}, {"models": []}, state()):
            with self.assertRaises(RuntimeError):
                verify_residency(self.x, Mock(return_value=data), remaining, True)

    @patch("runtime_profiles.time.sleep")
    def test_omlx_non_aspetta_oltre_la_scadenza(self, sleep):
        left = Mock(side_effect=[2, 1, TimeoutError()])
        with self.assertRaises(TimeoutError):
            verify_residency(self.x, Mock(return_value=state(False, True)), left, True)
        sleep.assert_called_once()


if __name__ == "__main__":
    unittest.main()
