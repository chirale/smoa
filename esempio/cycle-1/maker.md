# M1 · Simulazione senza LLM

## Azioni

In `mapper.py` ho sostituito `if duration` con `if duration is not None`
nel solo `export_json`.

## Risultato

Il ramo JSON ora include lo zero. Il codice CSV è invariato.
Le sei verifiche devono ancora stabilire se l'intervento basta.
