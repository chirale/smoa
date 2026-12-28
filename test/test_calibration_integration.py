"""Full calibration against a synthetic HTTP engine and file-editing CLI."""
import contextlib
import io
import json
import os
from pathlib import Path
import shlex
import socket
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

if os.name == "posix":
    from test.fixtures.filegnos import fake_filegnos
    import calibration
    import smoa


SERVER = r'''
import json
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, body):
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        assert self.path == '/v1/models'
        print('GET', self.path, flush=True)
        self.reply({'data': [{'id': 'fixture-model', 'loaded': True, 'backend': 'metal',
                              'quantization': 'Q4_K_M', 'context_length': 4096}]})

    def do_POST(self):
        assert self.path == '/v1/chat/completions'
        request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        assert request['model'] == 'fixture-model'
        assert request['max_tokens'] in (128, 256) and request['stream'] is False
        assert request['temperature'] == 0
        prompt = request['messages'][0]['content']
        if prompt.startswith('Investigate this Python function'):
            answer = {'fault_line': 2, 'input': 10, 'actual': 'small', 'expected': 'large'}
        elif prompt.startswith('Plan a minimal fix'):
            answer = {'edits': [{'file': 'lookup.py', 'strategy': 'membership_check'}],
                      'tests': ['missing_key', 'zero', 'false', 'empty_string', 'stored_none', 'ordinary_value']}
        elif prompt.startswith('Review this proposed fix'):
            answer = {'verdict': 'reject', 'input': [''], 'actual': [], 'expected': ['']}
        else:
            assert request['max_tokens'] == 128
            answer = {'answer': 42}
        print('POST', self.path, flush=True)
        self.reply({'choices': [{'message': {'content': json.dumps(answer)}}],
                    'usage': {'completion_tokens': 8}})

with HTTPServer(('127.0.0.1', int(sys.argv[1])), Handler) as server:
    print('Synthetic calibration engine, no inference hardware', flush=True)
    server.serve_forever()
'''


CLIENT = r'''
import json
from pathlib import Path
import sys

args = sys.argv[1:]
assert args[0] == 'run' and '--standalone' in args
assert args[args.index('--model') + 1] == 'stub/fixture-model'
assert args[args.index('--agent') + 1] == 'build'
assert 'filter_values.py' in args[-1]
path = Path('filter_values.py')
assert path.read_text().count('if value]') == 1
path.write_text(path.read_text().replace('if value]', 'if value is not None]'))
print(json.dumps({'type': 'tool_use', 'sessionID': 'fixture',
                  'part': {'state': {'status': 'completed'}}}))
print(json.dumps({'type': 'text', 'sessionID': 'fixture',
                  'part': {'text': 'Updated keep_values to remove only None.'}}))
print(json.dumps({'type': 'step_finish', 'sessionID': 'fixture',
                  'part': {'reason': 'stop', 'tokens': {'input': 80, 'output': 12}}}))
'''


@unittest.skipUnless(os.name == "posix", "Requires POSIX service process groups")
class CalibrationIntegrationTest(unittest.TestCase):
    def test_http_generation_file_repair_and_cleanup(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        out = root / "output"
        out.mkdir()
        server = root / "engine.py"
        server.write_text(SERVER)
        # A managed interpreter may live under a home directory with spaces.
        # A direct Python shebang would split the interpreter path.
        script = root / "client.py"
        script.write_text(CLIENT)
        client = root / "fake-opencode"
        client.write_text('#!/bin/sh\nexec ' + shlex.join([sys.executable, "-B", str(script)]) + ' "$@"\n')
        client.chmod(0o700)
        weights = root / "fixture.gguf"

        def string(value):
            raw = value.encode()
            return struct.pack("<Q", len(raw)) + raw

        weights.write_bytes(
            b"GGUF" + struct.pack("<IQQ", 3, 0, 2)
            + string("general.architecture") + struct.pack("<I", 8) + string("fixture")
            + string("general.file_type") + struct.pack("<II", 4, 15))
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        cfg = {
            "sequence": {"I1": "fixture", "P1": "fixture", "M1": "fixture"},
            "profiles": {"fixture": {
                "engine": "dwarfstar", "model": "fixture-model", "backend": "metal",
                "model_path": str(weights), "port": port,
                "start": [sys.executable, "-B", str(server), str(port)],
                "opencode_bin": str(client), "opencode_model": "stub/fixture-model",
                "context_tokens": 4096,
            }},
            "calibration": {"load_timeout": 10, "request_timeout": 5, "agent_timeout": 10},
            "stop_timeout": 2,
        }
        env = {"HOME": str(root), "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
               "PYTHONDONTWRITEBYTECODE": "1"}
        with patch.dict(os.environ, env), fake_filegnos(), patch("thermal.read_state", return_value="nominal"), \
                contextlib.redirect_stdout(io.StringIO()):
            report = calibration.run(cfg, out, smoa)

        self.assertEqual(report["state"], "completed")
        self.assertEqual(len(report["profiles"]), 1)
        row = report["profiles"][0]
        self.assertEqual(row["state"], "passed", row)
        self.assertEqual(row["metal"], {"backend": "metal", "verified": True, "source": "model-catalog"})
        self.assertEqual(row["weights"][0]["metadata"]["architecture"], "fixture")
        self.assertEqual(row["weights"][0]["metadata"]["quantization"]["label"], "Q4_K_M")
        self.assertEqual(row["weights"][0]["path"], str(weights))
        self.assertEqual(row["live_models"][0]["quantization"], "Q4_K_M")
        self.assertTrue(row["json"]["passed"])
        self.assertEqual(row["json"]["completion_tokens"], 8)
        self.assertTrue(row["coding"]["checks_completed"])
        self.assertTrue(row["coding"]["checks_read_only"])
        self.assertTrue(row["coding"]["only_expected_file_changed"])
        self.assertEqual(report["protocol"], 2)
        self.assertEqual(set(row["roles"]), {"investigation", "plan", "review", "make"})
        self.assertTrue(all(result["passed"] for result in row["roles"].values()))
        self.assertEqual(report["fingerprint"], calibration.identity(cfg))
        self.assertFalse(smoa.occupied(port))
        folder = out / "calibration-1"
        events = [json.loads(line) for line in (folder / "events.jsonl").read_text().splitlines()]
        self.assertEqual(events[-1]["event"], "stopped")
        self.assertEqual([e["event"] for e in events if e["event"] in {"start", "ready", "stopped"}],
                         ["start", "ready", "stopped"])
        self.assertEqual((folder / "load.server.log").read_text().count("POST /v1/chat/completions"), 4)
        self.assertIn("if value is not None", (folder / "repo/filter_values.py").read_text())
        self.assertEqual(json.loads((out / "calibration.json").read_text()), report)
        self.assertFalse((root / "repo").exists())


if __name__ == "__main__":
    unittest.main()
