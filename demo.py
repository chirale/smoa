"""Ambiente SMoA simulato. Nessun LLM, nessun accesso alla rete esterna."""

import argparse
import fcntl
import json
import runpy
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit


INITIAL = '''"""Conversione di un evento in campi da esportare."""


def export_json(event):
    duration = event.get("duration")
    return {"duration": duration} if duration else {}


def export_csv(event):
    duration = event.get("duration")
    return {"duration": duration} if duration else {}
'''


def seed(repo: Path) -> None:
    """Crea solo il sorgente di esempio, senza sovrascrivere file esistenti."""
    with (repo / "mapper.py").open("x", encoding="utf-8") as source:
        source.write(INITIAL)


def check() -> int:
    """Verifica il sorgente in uso senza import memorizzati tra un ciclo e l'altro."""
    mapper = runpy.run_path("mapper.py")
    cases = (
        ("zero", {"duration": 0}, {"duration": 0}),
        ("null", {"duration": None}, {}),
        ("assente", {}, {}),
    )
    failed = False
    for kind in ("json", "csv"):
        for label, event, expected in cases:
            actual = mapper["export_" + kind](event)
            ok = actual == expected
            failed |= not ok
            detail = "" if ok else f" (atteso {expected!r}, ottenuto {actual!r})"
            print(f"{'OK' if ok else 'KO'} {kind.upper()} · {label}{detail}")
    return int(failed)


REPORTS = {
    "I1": """## Tesi

La lettura potrebbe perdere lo zero. In `export_json`, però, `event.get("duration")`
restituisce `0` quando la chiave contiene zero. Questa osservazione smentisce l'ipotesi.

## Antitesi

La perdita potrebbe avvenire quando si costruisce l'uscita. Con `duration = 0`
la condizione `if duration` è falsa e la funzione restituisce `{}`.

## Quadro conoscitivo

Il percorso JSON distingue zero e `None` alla lettura, poi li tratta allo stesso modo.
Il contratto richiede di conservare lo zero e omettere il campo se nullo o assente.

## Questioni aperte

Il difetto osservato in JSON è circoscritto a quel formato o si riproduce anche in CSV?""",

    "P1": """## Revisione critica

L'indagine spiega il difetto JSON. Che sia l'unico percorso difettoso resta un'ipotesi.

## Sintesi progettuale

Isolare la prima modifica in `export_json`. Usare `duration is not None`
per includere lo zero e lasciare invariata la lettura del campo.

## Verifiche

Provare zero, null e campo assente in entrambi i formati. Se il difetto è solo JSON,
dopo la modifica passeranno sei casi su sei. Un errore CSV confuterà l'ipotesi.""",

    "M1": """## Azioni

In `mapper.py` ho sostituito `if duration` con `if duration is not None`
nel solo `export_json`.

## Risultato

Il ramo JSON ora include lo zero. Il codice CSV è invariato.
Le sei verifiche devono ancora stabilire se l'intervento basta.""",

    "I2": """## Tesi

La prima modifica potrebbe aver causato una regressione CSV. Il diff tocca solo
`export_json` e `export_csv` legge direttamente l'evento senza chiamare quella funzione.
Manca un percorso che spieghi questa regressione.

## Antitesi

Il difetto potrebbe essere già presente in CSV. La condizione invariata `if duration`
in `export_csv` restituisce `{}` per lo zero, proprio come indica il caso fallito.

## Quadro conoscitivo

Dopo M1 passano 5 verifiche su 6. Fallisce solo lo zero in CSV.
È confutata l'ipotesi che il difetto fosse limitato a JSON.
Entrambi i formati omettono già il campo nullo o assente.

## Questioni aperte

Quale condizione consente di conservare lo zero in CSV mantenendo i cinque casi già corretti?""",

    "P2": """## Revisione critica

Il caso fallito e il diff indicano una seconda condizione difettosa, indipendente
da JSON. I tre casi JSON riusciti offrono un riferimento per il comportamento richiesto.

## Sintesi progettuale

In `export_csv` usare `duration is not None` per decidere se includere il campo.
Conservare la lettura tramite `get` e la modifica JSON del primo ciclo.

## Verifiche

Ripetere i sei casi. Il caso CSV con zero deve ora restituire il campo con valore `0`.
Gli altri cinque devono restare corretti. Accettare la modifica solo con 6 esiti positivi.""",

    "M2": """## Azioni

In `mapper.py` ho sostituito la condizione di `export_csv` con `duration is not None`.
Ho mantenuto la correzione di `export_json`.

## Risultato

I due esportatori ora usano la stessa condizione. Zero soddisfa il controllo,
mentre null e campo assente producono `None`. Resta da eseguire la verifica finale.""",
}


def agent(phase: str) -> None:
    prompt = sys.stdin.read()
    if phase == "I2" and not all(s in prompt for s in ("KO CSV", "diff --git", "export_json")):
        raise SystemExit("I2 richiede il diff e il caso CSV fallito su M1.")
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
            raise SystemExit(f"Sorgente inatteso per export_{kind}. Nessuna modifica.")
    print(f"# {phase} · Simulazione senza LLM\n\n{REPORTS[phase]}")


def server(port: int, model_id: str, slot: Path, fault: str) -> None:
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
            reported = model_id + "-errato" if fault == "wrong" else model_id
            row = {"id":reported, "loaded":loaded, "is_loading":False}
            if fault == "never":
                self.reply(503, {"error":"Servizio non pronto"})
            elif path == "/v1/models":
                self.reply(200, {"data":[row]})
            elif path == "/api/health":
                self.reply(200, {"status":"ok"})
            elif path == "/api/inference/status":
                self.reply(200, {"model_identifier":active_path})
            elif path == "/v1/models/status":
                self.reply(200, {"models":[row]})
            else:
                self.reply(404, {"error":"Percorso sconosciuto"})

        def do_POST(self):
            nonlocal loaded, active_path
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            path = unquote(urlsplit(self.path).path)
            print("POST", path, flush=True)
            if path == "/api/inference/load" and model_id.startswith("U_"):
                active_path = json.loads(body)["model_path"]
                if Path(active_path).stem != model_id:
                    return self.reply(400, {"error":"Profilo errato"})
            elif path != f"/v1/models/{model_id}/load" or not model_id.startswith("X_"):
                return self.reply(404, {"error":"Operazione non prevista"})
            loaded = True
            self.reply(200, {"model":model_id, "status":"loaded"})

    with slot.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Slot già occupato. Avvio annullato.", file=sys.stderr, flush=True)
            raise SystemExit(1)
        with HTTPServer(("127.0.0.1", port), Handler) as http:
            print(f"Server simulato {model_id} · porta {port} · {fault}", flush=True)
            http.serve_forever()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    service = commands.add_parser("server")
    service.add_argument("port", type=int)
    service.add_argument("model_id")
    service.add_argument("slot", type=Path)
    service.add_argument("fault", choices=("ok", "never", "wrong"))
    commands.add_parser("agent").add_argument("phase", choices=REPORTS)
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
