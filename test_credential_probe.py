"""No live network or real credentials: active-service probe contract checks."""
import argparse
import io
import json
import unittest
from unittest.mock import Mock, patch

import credential_probe


class CredentialProbeTest(unittest.TestCase):
    def response(self, data=None, *, status=200, raw=None, content_type="application/json"):
        response = Mock(status=status)
        response.getheader.return_value = content_type
        body = json.dumps(data).encode() if raw is None else raw
        response.read1.side_effect = [body, b""]
        connection = Mock()
        connection.getresponse.return_value = response
        return connection

    def probe(self, engine, *connections, key=None):
        with patch("credential_probe.http.client.HTTPConnection", side_effect=connections) as constructor:
            result = credential_probe.probe(engine, 8123, key)
        return result, constructor

    def test_unsloth_management_and_catalog_must_both_validate(self):
        status = self.response({"active_model": "local/model", "model_identifier": "local/model"})
        models = self.response({"data": [{"id": "model"}]})
        result, constructor = self.probe("unsloth", status, models, key="synthetic-secret")
        self.assertEqual(result["state"], "verified")
        self.assertEqual([row["endpoint"] for row in result["endpoints"]],
                         ["/api/inference/status", "/v1/models"])
        self.assertEqual(constructor.call_count, 2)
        for connection in (status, models):
            self.assertEqual(connection.request.call_args.args[0], "GET")
            self.assertEqual(connection.request.call_args.kwargs["headers"]["Authorization"],
                             "Bearer synthetic-secret")
            connection.close.assert_called_once()
        self.assertNotIn("synthetic-secret", json.dumps(result))
        self.assertNotIn("local/model", json.dumps(result))
        for call in constructor.call_args_list:
            self.assertEqual(call.args, ("127.0.0.1", 8123))
            self.assertEqual(call.kwargs["timeout"], 2.0)

    def test_omlx_status_schema_and_empty_catalog_are_allowed(self):
        for rows in ([], [{"id": "local", "loaded": False, "is_loading": False}]):
            result, _ = self.probe("omlx", self.response({"models": rows}), self.response({"data": []}))
            self.assertEqual(result["state"], "verified")

    def test_inference_only_credential_cannot_pass_management_probe(self):
        for engine in ("unsloth", "omlx"):
            result, constructor = self.probe(engine, self.response(status=403))
            self.assertEqual(result["state"], "rejected")
            self.assertEqual(constructor.call_count, 1)

    def test_health_shaped_or_unknown_json_is_not_success(self):
        cases = (("unsloth", {"status": "ok"}), ("unsloth", {"active_model": 12}),
                 ("omlx", {"models": [{"id": "model"}]}), ("dwarfstar", {"data": [{}]}),
                 ("dwarfstar", {"data": [], "error": "synthetic-secret"}),
                 ("dwarfstar", []))
        for engine, data in cases:
            with self.subTest(engine=engine, data=data):
                result, _ = self.probe(engine, self.response(data))
                self.assertEqual(result["state"], "unsupported_response")
                self.assertNotIn("synthetic-secret", json.dumps(result))

    def test_redirect_is_not_followed_and_body_is_not_read(self):
        connection = self.response(status=302)
        result, constructor = self.probe("omlx", connection)
        self.assertEqual(result["state"], "unsupported_response")
        constructor.assert_called_once()
        connection.getresponse.return_value.read1.assert_not_called()

    def test_no_key_means_no_authorization_header(self):
        connection = self.response({"data": []})
        result, _ = self.probe("dwarfstar", connection)
        self.assertEqual(result["state"], "verified")
        self.assertNotIn("Authorization", connection.request.call_args.kwargs["headers"])

    def test_malformed_oversized_or_non_json_response_is_redacted(self):
        for raw, content_type in ((b"synthetic-secret", "application/json"),
                                  (b" " * (credential_probe._BODY_LIMIT + 1), "application/json"),
                                  (b"synthetic-secret", "text/html")):
            result, _ = self.probe("dwarfstar", self.response(raw=raw, content_type=content_type))
            self.assertEqual(result["state"], "unsupported_response")
            self.assertNotIn("synthetic-secret", json.dumps(result))

    def test_connection_errors_do_not_include_exception_text(self):
        for error in (ConnectionRefusedError("synthetic-secret"), TimeoutError("synthetic-secret")):
            connection = self.response({})
            connection.request.side_effect = error
            result, _ = self.probe("unsloth", connection)
            self.assertEqual(result["state"], "offline")
            self.assertNotIn("synthetic-secret", json.dumps(result))
            connection.close.assert_called_once()

    def test_invalid_engine_port_and_header_fail_before_network(self):
        cases = (("other", 8123, None), ("omlx", True, None), ("omlx", 80, None),
                 ("omlx", 65536, None), ("omlx", 8123, "secret\nheader"),
                 ("omlx", 8123, ""), ("omlx", 8123, "secret\N{SNOWMAN}"))
        for arguments in cases:
            with self.subTest(arguments=arguments), patch("credential_probe.http.client.HTTPConnection") as connect:
                with self.assertRaises(ValueError) as error:
                    credential_probe.probe(*arguments)
                self.assertNotIn("secret", str(error.exception))
                connect.assert_not_called()

    def test_command_resolves_key_in_memory_and_returns_status(self):
        parser = argparse.ArgumentParser()
        credential_probe.add_command(parser.add_subparsers(dest="mode"))
        arguments = parser.parse_args(["credential-probe", "--engine", "unsloth", "--port", "8123",
                                       "--key-env", "UNSLOTH_API_KEY"])
        output = io.StringIO()
        with patch("credential_probe.credential_store.resolve", return_value="synthetic-secret") as resolve, \
                patch("credential_probe.probe", return_value={"state": "verified"}) as probe, \
                patch("sys.stdout", output):
            code = credential_probe.main(arguments)
        self.assertEqual(code, 0)
        resolve.assert_called_once_with("UNSLOTH_API_KEY")
        probe.assert_called_once_with("unsloth", 8123, "synthetic-secret")
        self.assertNotIn("synthetic-secret", output.getvalue())

    def test_public_defaults_are_explicit_and_never_automatically_persisted(self):
        self.assertEqual(credential_probe.DEFAULTS,
                         {"unsloth": "not-needed", "omlx": "omlx", "dwarfstar": "dsv4-local"})
        arguments = argparse.Namespace(engine="omlx", port=8123, default=True, key_env=None)
        with patch("credential_probe.credential_store.resolve") as resolve, \
                patch("credential_probe.probe", return_value={"state": "rejected"}) as probe, \
                patch("sys.stdout", io.StringIO()):
            self.assertEqual(credential_probe.main(arguments), 1)
        resolve.assert_not_called()
        probe.assert_called_once_with("omlx", 8123, "omlx")

    def test_missing_explicit_credential_does_not_fall_back_to_default(self):
        arguments = argparse.Namespace(engine="omlx", port=8123, default=False, key_env="OMLX_API_KEY")
        with patch("credential_probe.credential_store.resolve", return_value=None), \
                patch("credential_probe.probe") as probe:
            with self.assertRaisesRegex(ValueError, "Credential unavailable"):
                credential_probe.main(arguments)
        probe.assert_not_called()


if __name__ == "__main__":
    unittest.main()
