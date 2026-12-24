# I2 · Simulazione senza LLM

## Tesi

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

Quale condizione consente di conservare lo zero in CSV mantenendo i cinque casi già corretti?
