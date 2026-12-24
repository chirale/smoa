# M2 · Simulazione senza LLM

## Azioni

In `mapper.py` ho sostituito la condizione di `export_csv` con `duration is not None`.
Ho mantenuto la correzione di `export_json`.

## Risultato

I due esportatori ora usano la stessa condizione. Zero soddisfa il controllo,
mentre null e campo assente producono `None`. Resta da eseguire la verifica finale.
