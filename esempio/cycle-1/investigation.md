# I1 · Simulazione senza LLM

## Tesi

La lettura potrebbe perdere lo zero. In `export_json`, però, `event.get("duration")`
restituisce `0` quando la chiave contiene zero. Questa osservazione smentisce l'ipotesi.

## Antitesi

La perdita potrebbe avvenire quando si costruisce l'uscita. Con `duration = 0`
la condizione `if duration` è falsa e la funzione restituisce `{}`.

## Quadro conoscitivo

Il percorso JSON distingue zero e `None` alla lettura, poi li tratta allo stesso modo.
Il contratto richiede di conservare lo zero e omettere il campo se nullo o assente.

## Questioni aperte

Il difetto osservato in JSON è circoscritto a quel formato o si riproduce anche in CSV?
