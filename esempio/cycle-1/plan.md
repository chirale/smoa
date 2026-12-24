# P1 · Simulazione senza LLM

## Revisione critica

L'indagine spiega il difetto JSON. Che sia l'unico percorso difettoso resta un'ipotesi.

## Sintesi progettuale

Isolare la prima modifica in `export_json`. Usare `duration is not None`
per includere lo zero e lasciare invariata la lettura del campo.

## Verifiche

Provare zero, null e campo assente in entrambi i formati. Se il difetto è solo JSON,
dopo la modifica passeranno sei casi su sei. Un errore CSV confuterà l'ipotesi.
