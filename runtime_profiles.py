"""Controlli dei servizi locali. Solo API di gestione, senza generazione."""

import http.client
from pathlib import Path
import time


def _read(p, api, left, route):
    """Ritenta le sole letture mentre il servizio risponde con 503 o non è pronto."""
    while True:
        timeout = min(3, left())
        try:
            data = api(p, route, timeout)
        except (ConnectionError, TimeoutError, http.client.RemoteDisconnected):
            time.sleep(min(.2, left()))
            continue
        if not isinstance(data, dict) or data.get("error"):
            raise RuntimeError(f"Stato non valido da {route}")
        return data


def _studio_active(p, api, left, path):
    status = _read(p, api, left, "/api/inference/status")
    if "active_model" not in status and "model_identifier" not in status:
        raise RuntimeError("Studio non segnala quale modello è attivo")
    for field in ("model_identifier", "active_model"):
        if status.get(field) is not None and not isinstance(status[field], str):
            raise RuntimeError("Studio ha restituito un identificativo non valido")
    identifier = status.get("model_identifier") or status.get("active_model")
    if identifier is None or identifier == "":
        return False
    # active_model può essere il solo nome del file, insufficiente a distinguere pesi omonimi.
    reported = Path(identifier)
    if not reported.is_absolute() or reported.resolve() != path:
        raise RuntimeError("Studio segnala un modello diverso o un percorso non verificabile")
    return True


def prepare(p, api, left):
    """Avvia il caricamento da disco su Studio prima di interrogare il catalogo."""
    if p.get("engine") != "unsloth" or not p.get("studio_model_path"):
        return
    if not p.get("key_env"):
        raise ValueError("Il caricamento esplicito di Studio richiede key_env")
    path = Path(p["studio_model_path"])
    if not path.is_absolute() or not (path.is_file() or path.is_dir()):
        raise ValueError("studio_model_path deve essere un percorso assoluto esistente")
    path = path.resolve(strict=True)
    _read(p, api, left, "/api/health")
    if _studio_active(p, api, left, path):
        return
    # Non ripetere il POST dopo un timeout. Il backend potrebbe averlo già accettato.
    result = api(p, "/api/inference/load", left(), {"model_path": str(path)})
    if (not isinstance(result, dict) or result.get("error")
            or not isinstance(result.get("model"), str) or not result["model"].strip()
            or not isinstance(result.get("status"), str) or not result["status"].strip()
            or result["status"].casefold() in {"error", "failed", "cancelled", "canceled"}):
        raise RuntimeError("Studio non ha confermato il caricamento")
    if not _studio_active(p, api, left, path):
        raise RuntimeError("Studio non segnala il modello attivo dopo il caricamento")


def verify_residency(p, api, left, after):
    """Restituisce True se il profilo richiesto è l'unico residente ed è pronto."""
    if p.get("engine") != "omlx" or not p.get("omlx_check_residency"):
        return False
    while True:
        records = _read(p, api, left, "/v1/models/status").get("models")
        if not isinstance(records, list):
            raise RuntimeError("oMLX non fornisce lo stato dei modelli")
        target = None
        for row in records:
            if (not isinstance(row, dict) or not isinstance(row.get("id"), str)
                    or not row["id"] or type(row.get("loaded")) is not bool
                    or type(row.get("is_loading")) is not bool):
                raise RuntimeError("oMLX non indica in modo univoco lo stato di ogni modello")
            if row["id"] == p["model"]:
                if target is not None:
                    raise RuntimeError("ID del profilo oMLX duplicato")
                target = row
            elif row["loaded"] or row["is_loading"]:
                raise RuntimeError("oMLX segnala un altro modello in memoria o in caricamento")
        if target is None:
            raise RuntimeError("Profilo assente dallo stato oMLX")
        if target["is_loading"]:
            time.sleep(min(.2, left()))
            continue
        if after and not target["loaded"]:
            raise RuntimeError("oMLX non ha caricato il modello richiesto")
        return target["loaded"]
