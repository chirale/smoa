"""Deterministic tests for prompt bounds, liveness and agent accounting."""
import json
import subprocess as sp
import unittest
from unittest.mock import Mock, patch

import supervision


def event(kind, **part):
    return json.dumps({"type":kind, "part":part}).encode()+b"\n"


class SupervisionTest(unittest.TestCase):
    def test_budget_keeps_instructions_and_request(self):
        required = ["Instructions", "Original café 🐈", "User note"]
        material = [("M1.diff", "start" + "🐈"*3000 + "end"), ("M1.checks", "test failed")]
        full, labels = supervision.fit_prompt(required,material,2048,0)
        reduced, _ = supervision.fit_prompt(required,material,2048,1)
        self.assertEqual(labels, ["M1.diff"])
        self.assertLessEqual(len(full.encode()),4096)
        self.assertLess(len(reduced.encode()), len(full.encode()))
        for part in required + ["start","end","test failed"]:
            self.assertIn(part,reduced)
        with self.assertRaisesRegex(supervision.Retryable,"prompt_too_large"):
            supervision.fit_prompt(["x"*4097], [], 2048, 0)

    def test_context_limit_from_launch_command(self):
        p = dict(engine="dwarfstar",start=["ds4-server","--ctx","8192"])
        self.assertEqual(supervision.context_window(p),8192)
        p.update(context_tokens=4096)
        self.assertEqual(supervision.context_window(p),4096)
        p.update(context_tokens=16384)
        self.assertEqual(supervision.context_window(p),8192)

    def test_invalid_limits_and_fallbacks(self):
        for config in (dict(agent_timeout=0),dict(idle_timeout=float("nan")),
                       dict(thermal_timeout=-1),dict(max_retries=True),dict(max_retries=4),
                       dict(fallbacks={"X":"other"}),dict(fallbacks={"P1":"other"})):
            with self.subTest(config=config), self.assertRaises(ValueError):
                supervision.validate(dict(profiles={},**config),("P1",))

    def monitor(self, chunks, *, state="nominal", server_exit=None, **cfg):
        # Like Popen.communicate, deliver all output so far after each timeout.
        now = 0.0
        data = b""
        self.events = []
        client = Mock(returncode=0)
        def communicate(timeout):
            nonlocal now, data
            now += timeout
            part = next(source)
            if part is None:
                return data, None
            data += part
            raise sp.TimeoutExpired("opencode",timeout,output=data)
        def emit(name, **fields):
            self.events.append((name,fields))
        source = iter(chunks)
        client.communicate.side_effect = communicate
        server = Mock()
        server.poll.return_value = server_exit
        with patch("supervision.time.monotonic",side_effect=lambda:now), \
                patch("thermal.read_state",return_value=state):
            return supervision.watch(client,server,cfg,1000,emit)

    def test_partial_lines_progress_and_metrics(self):
        first = event("step_finish", tokens={"input":72,"output":10})
        second = event("step_finish", tokens={"input":90,"output":6})
        self.monitor([first[:10],first[10:],second,None],idle_timeout=3)
        name, fields = self.events[-1]
        self.assertEqual(name,"agent_metrics")
        self.assertEqual(fields["peak_input_tokens"],90)
        self.assertEqual(fields["output_tokens"],16)
        self.assertEqual(fields["output_tok_s"],4)

    def test_pressure_only_restarts_continuing_tool_calls(self):
        with self.assertRaisesRegex(supervision.Retryable,"context_limit"):
            self.monitor([event("step_finish",tokens={"input":900},reason="tool-calls")])
        self.monitor([event("step_finish",tokens={"input":999},reason="stop"),None])
        self.assertIsNone(self.events[-1][1]["output_tok_s"])

    def test_truncated_output_does_not_pass_as_a_complete_report(self):
        with self.assertRaisesRegex(supervision.Retryable,"output_limit"):
            self.monitor([event("step_finish",reason="length",tokens={"output":400})])
        self.assertEqual(self.events[-1][1]["output_tokens"],400)

    def test_stop_on_critical_heat_or_dead_server(self):
        for kw, reason in (({"state":"critical"},"thermal_critical"),({"server_exit":1},"server_exit")):
            with self.assertRaisesRegex(supervision.Retryable,reason):
                self.monitor([],**kw)

    def test_hard_timeout_even_with_progress(self):
        with self.assertRaisesRegex(supervision.Retryable,"agent_timeout"):
            self.monitor([event("text",text="busy")]*3,agent_timeout=3,idle_timeout=2)

    def test_idle_heartbeat_is_not_progress(self):
        with self.assertRaisesRegex(supervision.Retryable,"idle_timeout"):
            self.monitor([event("retry")]*31,idle_timeout=31)
        self.assertEqual([name for name,_ in self.events],["thermal","heartbeat","agent_metrics"])


if __name__ == "__main__":
    unittest.main()
