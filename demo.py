"""Simulated SMoA environment. No LLM and no external network access."""

import argparse
import json
import runpy
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

import method


INITIAL = '''"""Convert an event into fields to export."""


def export_json(event):
    duration = event.get("duration")
    return {"duration": duration} if duration else {}


def export_csv(event):
    duration = event.get("duration")
    return {"duration": duration} if duration else {}
'''


def seed(repo: Path) -> None:
    """Create only the example source, without overwriting existing files."""
    with (repo / "mapper.py").open("x", encoding="utf-8") as source:
        source.write(INITIAL)


def check() -> int:
    """Check the current source without caching imports across cycles."""
    mapper = runpy.run_path("mapper.py")
    cases = (
        ("zero", {"duration": 0}, {"duration": 0}),
        ("null", {"duration": None}, {}),
        ("missing", {}, {}),
    )
    failed = False
    for kind in ("json", "csv"):
        for label, event, expected in cases:
            actual = mapper["export_" + kind](event)
            ok = actual == expected
            failed |= not ok
            detail = "" if ok else f" (expected {expected!r}, got {actual!r})"
            print(f"{'OK' if ok else 'FAIL'} {kind.upper()} · {label}{detail}")
    return int(failed)


REPORTS = {
    "I1": """## Thesis

Reading the field might lose zero. In `export_json`, however, `event.get("duration")`
returns `0` when the key contains zero. This observation disproves the hypothesis.

## Antithesis

The value might be lost when constructing the output. With `duration = 0`,
the condition `if duration` is false and the function returns `{}`.

## Findings

The JSON path distinguishes zero from `None` when reading, then treats them alike.
The contract requires preserving zero and omitting the field if it is null or missing.

## Open questions

Is the defect observed in JSON limited to that format, or does it also occur in CSV?""",

    "P1": """## Critical review

The investigation explains the JSON defect. Whether it is the only faulty path remains a hypothesis.

## Design synthesis

Limit the first change to `export_json`. Use `duration is not None`
to include zero and leave field reading unchanged.

## Checks

Test zero, null, and a missing field in both formats. If the defect only affects JSON,
all six cases will pass after the change. A CSV failure will disprove the hypothesis.""",

    "M1": """## Actions

In `mapper.py`, I replaced `if duration` with `if duration is not None`
in `export_json` only.

## Result

The JSON branch now includes zero. The CSV code is unchanged.
The six checks still need to establish whether this change is sufficient.""",

    "I2": """## Thesis

The first change might have caused a CSV regression. The diff only touches
`export_json`, and `export_csv` reads the event directly without calling that function.
There is no code path that explains such a regression.

## Antithesis

The defect might already exist in CSV. The unchanged condition `if duration`
in `export_csv` returns `{}` for zero, exactly as the failing case shows.

## Findings

After M1, 5 of 6 checks pass. Only zero in CSV fails.
The hypothesis that the defect was limited to JSON is disproved.
Both formats already omit null or missing fields.

## Open questions

Which condition preserves zero in CSV while keeping the five passing cases correct?""",

    "P2": """## Critical review

The failing case and the diff point to a second faulty condition, independent
of JSON. The three passing JSON cases provide a reference for the required behavior.

## Design synthesis

In `export_csv`, use `duration is not None` to decide whether to include the field.
Keep reading through `get` and preserve the JSON change from the first cycle.

## Checks

Repeat all six cases. The CSV case with zero must now return the field with value `0`.
The other five must remain correct. Accept the change only if all 6 checks pass.""",

    "M2": """## Actions

In `mapper.py`, I replaced the condition in `export_csv` with `duration is not None`.
I preserved the correction in `export_json`.

## Result

Both exporters now use the same condition. Zero satisfies the check,
while null and a missing field produce `None`. The final check still needs to run.""",
}


def agent(phase: str) -> None:
    role, cycle = method.split_phase(phase)
    prompt = sys.stdin.read()
    if phase == "I2" and not all(s in prompt for s in ("FAIL CSV", "diff --git", "export_json")):
        raise SystemExit("I2 requires the diff and the CSV case that failed after M1.")
    if phase in ("M1", "M2"):
        path = Path("mapper.py")
        code = path.read_text(encoding="utf-8")
        kind = "json" if phase == "M1" else "csv"
        function = "def export_" + kind + "(event):"
        old = function + INITIAL.split(function, 1)[1].split("\n\n", 1)[0].rstrip()
        new = old.replace("if duration else", "if duration is not None else")
        if old in code:
            path.write_text(code.replace(old, new, 1), encoding="utf-8")
        elif new not in code:
            raise SystemExit(f"Unexpected source for export_{kind}. No changes made.")
    report = REPORTS.get(phase)
    if cycle > 2:
        # Additional cycles demonstrate validation, without repeating completed edits.
        report = "\n\n".join("## " + heading + "\n\n" + text for heading, text in zip(
            method.ROLES[role], {
                "I": ("Both exporters may preserve zero now.",
                      "A remaining zero/null/missing counterexample would disprove that claim.",
                      f"Review the M{cycle - 1} diff and all six passing checks; both conditions preserve zero.",
                      "No unresolved case appears in this fixed fixture."),
                "P": ("The preceding checks cover both exporters and all three fixture cases.",
                      "Validate the existing correction without changing the source.",
                      "Repeat all six cases; every case must pass."),
                "M": ("Left mapper.py unchanged; both corrections are already present.",
                      "The supervisor must repeat the fixture checks."),
            }[role]))
    print(f"# {phase} · Simulation without an LLM\n\n{report}")


def server(port: int, model_id: str, slot: Path, fault: str) -> None:
    import fcntl
    loaded = model_id.startswith("D_")
    active_path = None

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, payload):
            body = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = urlsplit(self.path).path
            reported = model_id + "-wrong" if fault == "wrong" else model_id
            row = {"id":reported, "loaded":loaded, "is_loading":False}
            if fault == "never":
                self.reply(503, {"error":"Service not ready"})
            elif path == "/v1/models":
                self.reply(200, {"data":[row]})
            elif path == "/api/health":
                self.reply(200, {"status":"ok"})
            elif path == "/api/inference/status":
                self.reply(200, {"model_identifier":active_path})
            elif path == "/v1/models/status":
                self.reply(200, {"models":[row]})
            else:
                self.reply(404, {"error":"Unknown path"})

        def do_POST(self):
            nonlocal loaded, active_path
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            path = unquote(urlsplit(self.path).path)
            print("POST", path, flush=True)
            if path == "/api/inference/load" and model_id.startswith("U_"):
                active_path = json.loads(body)["model_path"]
                if Path(active_path).stem != model_id:
                    return self.reply(400, {"error":"Wrong profile"})
            elif path != f"/v1/models/{model_id}/load" or not model_id.startswith("X_"):
                return self.reply(404, {"error":"Unexpected operation"})
            loaded = True
            self.reply(200, {"model":model_id, "status":"loaded"})

    with slot.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Slot already occupied. Startup cancelled.", file=sys.stderr, flush=True)
            raise SystemExit(1)
        with HTTPServer(("127.0.0.1", port), Handler) as http:
            print(f"Simulated server {model_id} · port {port} · {fault}", flush=True)
            http.serve_forever()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    service = commands.add_parser("server")
    service.add_argument("port", type=int)
    service.add_argument("model_id")
    service.add_argument("slot", type=Path)
    service.add_argument("fault", choices=("ok", "never", "wrong"))
    commands.add_parser("agent").add_argument("phase")
    commands.add_parser("check")
    args = parser.parse_args()
    if args.command == "check":
        return check()
    if args.command == "agent":
        agent(args.phase)
    else:
        server(args.port, args.model_id, args.slot, args.fault)
    return 0


if __name__ == "__main__":
    sys.exit(main())
