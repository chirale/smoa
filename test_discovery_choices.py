"""Synthetic interactive variant choices; no services, history, or model reads."""
import contextlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import discovery


class DiscoveryChoicesTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.family = "localcoder"
        self.enterContext(patch.dict(discovery.FAMILIES, {self.family: (self.family,)}))
        self.weights = [dict(name=name, path=str(self.root / (name + ".gguf")), aliases=[],
                             complete=True, format="gguf", bytes=1024**3)
                        for name in ("localcoder-q4", "localcoder-q8")]

    def route(self, model="localcoder", provider="ds4", server_id=None):
        return dict(provider=provider, model=model, server_id=server_id or model,
                    port=8100, engine="dwarfstar")

    def choose(self, routes, answers, *, weights=None, chosen=None, binding=None):
        output = io.StringIO()
        with patch("builtins.input", side_effect=answers), contextlib.redirect_stderr(output):
            result = discovery.choose_interactive(self.family, "dwarfstar",
                self.weights if weights is None else weights, routes, [], chosen, binding)
        return result, output.getvalue()

    def test_selects_weight_variant_and_displays_paths_and_size(self):
        result, output = self.choose([self.route()], ["2"])
        self.assertEqual(result[0], self.weights[1])
        self.assertEqual(result[1]["model"], self.family)
        self.assertIn(self.weights[0]["path"], output)
        self.assertIn(self.weights[1]["path"], output)
        self.assertIn("1.00 GiB", output)

    def test_selects_route_without_changing_unique_weights(self):
        routes = [self.route("localcoder-q4", provider=name) for name in ("one", "two")]
        result, output = self.choose(routes, ["2"], weights=self.weights[:1])
        self.assertEqual(result[0], self.weights[0])
        self.assertEqual(result[1], routes[1])
        self.assertIn("two/localcoder-q4", output)
        self.assertIn("port 8100", output)

    def test_two_choices_resolve_both_ambiguities(self):
        routes = [self.route(provider=name) for name in ("one", "two")]
        result, _ = self.choose(routes, ["2", "1"])
        self.assertEqual(result[0], self.weights[1])
        self.assertEqual(result[1], routes[0])
        self.assertEqual(result[4], "manual")

    def test_unambiguous_exact_match_never_prompts(self):
        route = self.route("localcoder-q8")
        result, output = self.choose([route], [AssertionError("Unexpected prompt")])
        self.assertEqual(result[:2], (self.weights[1], route))
        self.assertEqual(output, "")

    def test_skipping_or_eof_preserves_ambiguity(self):
        for answer in ("", "0", EOFError()):
            with self.subTest(answer=answer):
                result, _ = self.choose([self.route()], [answer])
                self.assertIsNone(result[0])
                self.assertEqual(result[2], self.weights)
                self.assertEqual(result[4], "incomplete")

    def test_invalid_input_retries_instead_of_guessing(self):
        result, output = self.choose([self.route()], ["wrong", "3", "-1", "1"])
        self.assertEqual(result[0], self.weights[0])
        self.assertEqual(output.count("Choose a number from 0 to 2."), 3)

    def test_singleton_mismatched_ids_need_confirmation(self):
        route = self.route("localcoder-q5")
        for answer, confirmed in (("yes", True), ("n", False), (EOFError(), False)):
            with self.subTest(answer=answer):
                result, output = self.choose([route], [answer], weights=self.weights[:1])
                self.assertIn("The identifiers differ", output)
                self.assertEqual(result[1], route if confirmed else None)
                self.assertEqual(result[4], "manual" if confirmed else "needs confirmation")

    def test_explicit_bindings_are_not_changed_or_prompted(self):
        route = self.route("localcoder-q5")
        result, output = self.choose([route], [AssertionError("Unexpected prompt")],
            chosen=self.weights[0]["path"], binding="ds4/localcoder-q5")
        self.assertEqual(result[:2], (self.weights[0], route))
        self.assertEqual(output, "")


if __name__ == "__main__":
    unittest.main()
