# P2 · Simulazione senza LLM

## Revisione critica

Il caso fallito e il diff indicano una seconda condizione difettosa, indipendente
da JSON. I tre casi JSON riusciti offrono un riferimento per il comportamento richiesto.

## Sintesi progettuale

In `export_csv` usare `duration is not None` per decidere se includere il campo.
Conservare la lettura tramite `get` e la modifica JSON del primo ciclo.

## Verifiche

Ripetere i sei casi. Il caso CSV con zero deve ora restituire il campo con valore `0`.
Gli altri cinque devono restare corretti. Accettare la modifica solo con 6 esiti positivi.
