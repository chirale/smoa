"""Offline tests for OpenCode JSON events, recovery and command boundaries."""

import json
import unittest

import opencode_client as client


def event(kind, **fields):
    return json.dumps({"type": kind, "sessionID": "private", **fields}, ensure_ascii=False)


class OpenCodeClientTest(unittest.TestCase):
    def test_command_supports_later_cycles(self):
        for phase, agent in (("I3", "plan"), ("P12", "plan"), ("M12", "build")):
            argv = client.command({"opencode_model":"local/qwen"}, phase, "Inspect the fixture")
            self.assertEqual(argv[argv.index("--agent") + 1], agent)
            self.assertEqual(argv[argv.index("--title") + 1], "SMoA-" + phase)

    def test_command_utf8_limit(self):
        profile = {"opencode_model": "local/qwen"}
        self.assertEqual(client.MAX_PROMPT_BYTES, 96 * 1024)
        prompt = "à" * (client.MAX_PROMPT_BYTES // 2)
        argv = client.command(profile, "M1", prompt)
        self.assertEqual(argv[-2:], ["--", prompt])
        self.assertEqual(argv[argv.index("--agent") + 1], "build")
        with self.assertRaisesRegex(ValueError, "96 KiB"):
            client.command(profile, "I1", prompt + "x")

    def test_recoverable_events(self):
        body = {"error": {"code": "context_length_exceeded", "type": "invalid_request_error"}}
        cases = [
            ("context_limit", {"name": "ContextOverflowError", "data": {"message": "private"}}),
            ("context_limit", {"type": "provider.invalid-request", "status": 400,
                               "message": "Bad request", "response": {"body": json.dumps(body)}}),
            ("context_limit", {"type": "provider.invalid-request", "status": 400,
                               "message": "Prompt has 8192 tokens, but the configured context size is 8192 tokens"}),
            ("context_limit", {"name": "APIError", "data": {"statusCode": 400,
                               "message": "This model's maximum context length is 8192 tokens"}}),
            ("request_error", {"type": "provider.transport", "message": "Disconnected"}),
            ("request_error", {"type": "provider.internal", "status": 500}),
            ("request_error", {"name": "APIError", "data": {"statusCode": 503}}),
            ("request_error", {"name": "APIError", "data": {"isRetryable": True}}),
            ("request_error", {"type": "provider.internal", "status": 503,
                               "response": {"body": '{"error":{"type":"invalid_request_error"}}'}}),
            ("request_error", "DwarfStar: request error"),
        ]
        for reason, error in cases:
            with self.subTest(error=error):
                line = event("error", error=error)
                self.assertEqual(client.classify_error(line), reason)
                info = client.event_info(line)
                self.assertEqual(info["reason"], reason)
                self.assertFalse(info["progress"])
                with self.assertRaises(client.RecoverableError) as caught:
                    client.parse(event("text", part={"text": "unfinished"}) + "\n" + line)
                self.assertIsInstance(caught.exception, ValueError)
                self.assertEqual(caught.exception.reason, reason)
                self.assertEqual(str(caught.exception), "OpenCode reported an error on line 2.")
        line = event("session.error", properties={"error": {"name": "ContextOverflowError"}})
        self.assertEqual(client.event_info(line)["reason"], "context_limit")

    def test_stderr(self):
        for message in ("HTTP 502", "HTTP/1.1 503", "status code: 429", "ECONNRESET",
                        "connect ECONNREFUSED", "TypeError: fetch failed", "Request timed out",
                        "ds4-server: \x1b[31mRequest Error\x1b[0m", "DwarfStar RequestError"):
            with self.subTest(message=message):
                self.assertEqual(client.classify_error(message), "request_error")
        for message in ("context window exceeded", "input exceeds the available context size",
                        "prompt is too long", "Qwen ContextOverflowError"):
            with self.subTest(message=message):
                self.assertEqual(client.classify_error(message), "context_limit")

    def test_permanent_errors(self):
        for error in (
            "request error: unauthorized", "Invalid request error", "Request error: HTTP 404",
            "API key missing", "ConfigInvalidError: request error", "tool failed: ECONNRESET",
            {"type": "provider.auth", "message": "request error"},
            {"type": "provider.no-route", "message": "network error"},
            {"type": "provider.transport", "message": "certificate verify failed"},
            {"type": "tool.execution", "message": "HTTP 500"},
            {"name": "APIError", "data": {"statusCode": 403, "isRetryable": True}},
            {"name": "APIError", "data": {"statusCode": 400, "message": "request error"}},
            {"name": "APIError", "data": {"isRetryable": False, "message": "request error"}},
            {"message": "private", "headers": {"secret": "context_length_exceeded"}},
        ):
            with self.subTest(error=error):
                line = event("error", error=error)
                self.assertIsNone(client.classify_error(line))
                self.assertIsNone(client.event_info(line)["reason"])
                with self.assertRaises(ValueError) as caught:
                    client.parse(line)
                self.assertNotIsInstance(caught.exception, client.RecoverableError)
                self.assertNotIn("private", str(caught.exception))

    def test_progress_does_not_expose_or_classify_content(self):
        text = "private: request error, HTTP 500"
        for line in (event("step_start"), event("step_finish"),
                     event("text", part={"text": text}), event("reasoning", part={"text": text}),
                     event("tool_use", part={"state": {"status": "completed", "output": text}})):
            with self.subTest(line=line):
                self.assertEqual(client.event_info(line), {
                    "progress": True, "input_tokens": None, "output_tokens": None,
                    "reason": None, "continuing": False,
                })
                self.assertIsNone(client.classify_error(line))

    def test_idle_events_and_tool_failure(self):
        retry = event("retry", error={"type": "provider.transport", "status": 502})
        wait = event("background_wait", jobs=[{"title": "HTTP 500"}])
        tool = event("tool_use", part={"state": {"status": "error", "error": "private: HTTP 500"}})
        for line in ("", "noise", "{}", "[]", '{"type":[]}', '{"type":"text","part":null}',
                     event("text", part={"text": " "}), event("unknown"), wait, retry, tool):
            with self.subTest(line=line):
                self.assertEqual(client.event_info(line), {
                    "progress": False, "input_tokens": None, "output_tokens": None,
                    "reason": None, "continuing": False,
                })
        self.assertIsNone(client.classify_error(retry + "\n" + wait + "\n" + tool))
        with self.assertRaisesRegex(ValueError, "OpenCode tool failed"):
            client.parse(tool)
        text = "ok\u2028next"
        self.assertEqual(client.parse("\n".join([retry, wait, event("text", part={"text": text})])), text)

    def test_step_usage(self):
        tokens = {"input": 20, "output": 5, "reasoning": 100, "cache": {"read": 8, "write": 2}}
        line = event("step_finish", part={"reason": "tool-calls", "tokens": tokens})
        self.assertEqual(client.event_info(line), {
            "progress": True, "input_tokens": 30, "output_tokens": 5,
            "reason": None, "continuing": True,
        })
        final = event("step_finish", part={"reason": "stop", "tokens": {"input": 0, "output": 0}})
        info = client.event_info(final)
        self.assertFalse(info["continuing"])
        self.assertEqual((info["input_tokens"], info["output_tokens"]), (0, 0))
        for invalid in (False, -1, 1.5, "20", None, {}, 2**53):
            line = event("step_finish", part={"tokens": {"input": invalid, "output": invalid}})
            self.assertIsNone(client.event_info(line)["input_tokens"])
            self.assertIsNone(client.event_info(line)["output_tokens"])

    def test_strict_result_validation(self):
        line = event("text", part={"text": "private"})
        for bad in ("[]", "private", '{"type":"step_finish","tokens":NaN}',
                    '{"type":"text","part":null}', '{"type":"step_start","sessionID":"other"}'):
            with self.subTest(bad=bad), self.assertRaises(ValueError) as caught:
                client.parse(line + "\n" + bad)
            self.assertNotIn("private", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
