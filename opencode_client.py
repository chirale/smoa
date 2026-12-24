"""Composizione del comando OpenCode V2 e lettura dei risultati, senza I/O."""

import json
import re


def command(profile: dict, phase: str, prompt: str) -> list[str]:
    """Costruisce argv per una sessione nuova, da eseguire senza shell."""
    match = re.fullmatch(r"(?:[12][_-]?)?([IPM])(?:[_-]?[12])?", phase.upper())
    if not match:
        raise ValueError("Fase IPM non riconosciuta.")
    agent = "build" if match.group(1) == "M" else "plan"
    model = profile.get("opencode_model")
    if not isinstance(model, str) or not re.fullmatch(r"[^\s/\x00-][^\s/\x00]*/[^\s/\x00][^\s\x00]*", model):
        raise ValueError("Indicare il modello OpenCode nel formato provider/modello.")
    binary = profile.get("opencode_bin", "opencode")
    if not isinstance(binary, str) or not binary.strip() or "\x00" in binary:
        raise ValueError("Percorso di OpenCode non valido.")
    if not isinstance(prompt, str) or not prompt.strip() or "\x00" in prompt:
        raise ValueError("Istruzioni mancanti o non valide.")
    # Margine sotto il limite comune di 128 KiB per singolo argomento.
    try:
        size = len(prompt.encode("utf-8"))
    except UnicodeError:
        raise ValueError("Istruzioni non codificabili in UTF-8.") from None
    if size > 96 * 1024:
        raise ValueError("Istruzioni oltre 96 KiB. Ridurre il testo e citare i file.")
    return [
        binary, "run", "--standalone", "--agent", agent, "--model", model,
        "--title", f"SMoA-{phase}", "--format", "json", "--", prompt,
    ]


def _invalid_constant(_: str) -> None:
    raise ValueError("Costante JSON non valida.")


def parse(text: str) -> str:
    """Legge solo stdout NDJSON. Il chiamante verifica exit code e artefatti."""
    chunks: list[str] = []
    session = None
    # Usare LF, non splitlines, perché U+2028 è valido nel testo di un evento.
    for number, line in enumerate(text.split("\n"), 1):
        if not line.strip():
            continue
        invalid = f"Evento OpenCode non valido alla riga {number}."
        try:
            event = json.loads(line, parse_constant=_invalid_constant)
        except (ValueError, RecursionError):
            raise ValueError(invalid) from None
        if not isinstance(event, dict):
            raise ValueError(invalid)
        kind = event.get("type")
        if not isinstance(kind, str) or not kind.strip():
            raise ValueError(invalid)
        if "sessionID" in event:
            sid = event["sessionID"]
            if not isinstance(sid, str) or not sid.strip():
                raise ValueError(invalid)
            if session is not None and session != sid:
                raise ValueError("Più sessioni nello stesso risultato OpenCode.")
            session = sid
        if kind in {"error", "session.error"} or (
            kind != "retry" and event.get("error") is not None
        ):
            raise ValueError(f"OpenCode ha segnalato un errore alla riga {number}.")
        if kind == "text":
            part = event.get("part")
            if not isinstance(part, dict) or not isinstance(part.get("text"), str):
                raise ValueError(invalid)
            chunks.append(part["text"])
        elif kind == "tool_use":
            part = event.get("part")
            state = part.get("state") if isinstance(part, dict) else None
            if not isinstance(state, dict) or state.get("status") not in {"completed", "error"}:
                raise ValueError(invalid)
            if state["status"] == "error":
                raise ValueError(f"Strumento OpenCode fallito alla riga {number}.")
        # retry e background_wait sono notifiche, non un esito terminale.
    result = "".join(chunks).strip()
    if not result:
        raise ValueError("OpenCode non ha restituito testo.")
    try:
        result.encode("utf-8")
    except UnicodeError:
        raise ValueError("Testo OpenCode non codificabile in UTF-8.") from None
    return result
