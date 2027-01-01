# Piano Redis + Markdown per la ripresa di SMoA

**Proposta del 1° gennaio 2027.** Base di lavoro [SMoA master · 3bf17c3d](https://github.com/chirale/smoa/tree/3bf17c3d054e4d8356b0e3acbc5487f3cfacf53585c794c84c865deab2125fd7) e [Filegnos master · cb9c7d99](https://github.com/chirale/filegnos/tree/cb9c7d9933d28a37afa203a6903e5cf56e9ed3db0f188e60f102741f26cd8a5e). Gli interventi, i comandi e i test di ripresa descritti qui sono da implementare.

**Decisione proposta per una macchina e un clone.** SMoA decide il passo successivo leggendo un checkpoint Markdown verificato. Filegnos usa il proprio SQLite per trovare le risorse. Redis offre una vista condivisa dell’esecuzione e, se necessario, coordina i processi. La prima versione deve poter riprendere una run locale con la wheel Filegnos già distribuita e senza avviare Redis.

**Prova decisiva.** Dopo M1, perdere Redis e ricostruire l’indice Filegnos. Se la ricevuta di M1 è valida e mancano i checks, eseguire i checks. Se anche questi sono registrati e la run prevede due cicli, ripartire da I2 con i profili già scelti. Se M1 ha modificato il clone e manca un esito verificabile, conservare il lavoro e chiedere una revisione. In tutti e tre i casi evitare una seconda invocazione automatica di M1.

## 1. Responsabilità e dati

| Proprietario | Cosa scrive | Cosa decide alla ripresa |
| --- | --- | --- |
| Filegnos · SQLite | Radici, copertura, file e metadati di modelli, eseguibili e sorgenti, simboli e relazioni | Quali risorse risultano indicizzate. SMoA verifica quelle necessarie prima dell’uso |
| SMoA · Markdown e artefatti privati | Contratto risolto, tentativi, decisioni umane, intenzioni di avvio, ricevute, riferimenti e impronte | Quale transizione è autorizzata. Fa fede la catena raggiungibile da `CURRENT.md` |
| SMoA · Redis opzionale | Stato pubblicato, generazione e digest, ID pronti, notifiche, heartbeat, eventuale lease | Chi può prelevare un lavoro in modalità coordinata. Ogni richiesta va riconfermata sul disco locale |
| SMoA · Git, OpenCode e sistema operativo | Clone e riferimenti Git, sessione quando osservabile, processi e gruppi di processi | Quali effetti sono ancora attivi o già avvenuti. Ogni divergenza incerta sospende l’azione interessata |

Per pianificare le modifiche, partire dalle sezioni [Filegnos](#2-interventi-su-filegnos) e [SMoA](#3-interventi-su-smoa). La [matrice di accettazione](#6-matrice-di-accettazione) associa gli interventi alle prove.

La generazione di una radice Filegnos, la generazione del checkpoint SMoA e il token di attivazione hanno significati distinti. Una scansione può cambiare la prima senza cambiare il lavoro. Una transizione cambia la seconda. Una nuova acquisizione della run cambia il terzo.

### Cosa cambia dopo Suplex

Suplex [ha sostituito Temporal con un motore locale](https://github.com/meiji-industries/suplex/commit/6656d0dc86e500429fb0f1ddfd795394947fd162) e [ha reso atomica la registrazione di comandi e stato](https://github.com/meiji-industries/suplex/commit/4083518fcba21f4113aeb2f177508a0309472468). Usava già [SQLite e file per i documenti grandi](https://github.com/meiji-industries/suplex/blob/4c88c96ed40a000e1545446a976cbe0d0e5266ae/README.md#L43-L47). Qui il confine equivalente è la pubblicazione locale di un puntatore che lega stato e ricevute. La ripartizione tra i due progetti è una scelta per SMoA.

| Evidenza da Suplex | Regola da applicare | Prova |
| --- | --- | --- |
| [Conflitti fra analisi e recupero su SQLite](https://github.com/meiji-industries/suplex/commit/97dbf44567b8b7979df1dcd73125c49064a17cbb) | Nessuna scrittura di fase nel DB dell’inventario. Separare le scansioni dai tentativi | F03, S01 |
| [Recupero di richieste già accettate](https://github.com/meiji-industries/suplex/blob/main/docs/architecture/recovery.md) | Salvare l’intenzione prima del lancio, correlare subito la sessione, poi verificare effetti e risultato | S02, S03 |
| [Tentativi distinti scartati per ID riusato](https://github.com/meiji-industries/suplex/commit/680798a088c58bcadd01ed59a7ff9e6d154d3f03) | Stesso ID alla riconsegna, ID nuovo per un nuovo tentativo autorizzato | S04, R05 |
| [Polling a 50 ms](https://github.com/meiji-industries/suplex/commit/73268da84c16a0e65d9b3f694178cc578909d163) e [2,7 milioni di snapshot di un task bloccato](https://github.com/meiji-industries/suplex/commit/a3f155b2d3efeb13485d62139f2a0e6d5427c98a) | Risveglio su eventi e scadenze. A stato invariato, zero nuovi checkpoint | S05 |
| [Fine dei vincoli di replay](https://github.com/meiji-industries/suplex/blob/f1da8a8e3929ef282ec8dbed40357b8002e929a0/AGENTS.md#L68-L75) e [crescita dei dati](https://github.com/meiji-industries/suplex/pull/116) | Versionare lo schema, provare gli aggiornamenti su run sospese, eliminare solo dati rigenerabili | S06, S07 |

## 2. Interventi su Filegnos

**Per la v1 bastano le API esistenti.** Il lavoro immediato in [chirale/filegnos](https://github.com/chirale/filegnos) consiste nel documentare e testare il contratto. Nessuna tabella per run, fasi IPM o lease. Il socket rimane in sola lettura. Il codice di Filegnos resta indipendente da SMoA, Redis e OpenCode.

| Ordine | Intervento in Filegnos | Consegna verificabile |
| --- | --- | --- |
| FG1 · ora | Precisare in [docs/api.md](https://github.com/chirale/filegnos/blob/master/docs/api.md#L81-L114) i limiti di `capabilities`, `status`, `get` e delle pagine di `search` ed `engines`. Documentare radice proprietaria, esclusioni, copertura incompleta ed errori | Esempi di risposte v1 e test del socket con campi opzionali, pagine e radici sovrapposte |
| FG2 · ora | Coprire con test in Filegnos le interazioni tra [scan e radici](https://github.com/chirale/filegnos/blob/master/filegnos/core.py#L229-L271), [enrich](https://github.com/chirale/filegnos/blob/master/filegnos/core.py#L510-L566) e lettori attivi | Una nuova scansione può incrementare `generation` anche a file invariati. L’arricchimento può aggiornare i metadati a generazione invariata. Ogni query legge dati confermati, più pagine possono osservare istanti diversi |
| FG3 · solo se serve | Se un lettore richiede una vista stabile fra più query, valutare una capacità opzionale per distinguere ricreazione dell’indice e revisione dei dati interrogati. Aggiornare la revisione nella transazione che rende visibile il cambiamento | Un client che la supporta scarta letture miste anche dopo `enrich` o ricostruzione. I client v1 continuano a funzionare |
| FG4 · facoltativo | Validare l’indicizzazione ordinaria di una directory separata di metadati pubblicabili, preparata da SMoA. Usare le regole generiche di esclusione e copertura | L’indice può essere cancellato e rigenerato. Filegnos non interpreta il protocollo IPM e non scandisce la directory privata della run per questo scopo |

Il servizio può lavorare in background anche senza `--watch`. Il [servizio gestito da SMoA](FILEGNOS.md#L56-L62) disattiva l’arricchimento automatico. Un servizio già in uso può avere impostazioni diverse. Conservare queste impostazioni e testare entrambe le configurazioni.

## 3. Interventi su SMoA

Partire da `master`. Mantenere setup e inventario, discovery, calibrazione, assegnazione dei ruoli, sequenza e cicli IPM, fallback, review I2, controlli termici, `serve`, checks e commit opzionale nel clone privato. La ripresa copre le nuove esecuzioni `run` e `demo` sulla stessa macchina. Calibrazione, `probe`, `benchmark` e vecchie directory di output restano fuori dal protocollo di ripresa.

| Ordine | Intervento in SMoA | Criterio di chiusura |
| --- | --- | --- |
| SM1 · contratto | Estrarre da [smoa.py](../smoa.py) un unico esecutore per `run` e `resume`. Usare [method.py](../method.py) per ordine, dipendenze e validazione. Separare decisioni, azioni e ricevute | A01–A09. La decisione successiva è testabile senza avviare motori |
| SM2 · persistenza locale | Congelare la configurazione dopo la scelta dei ruoli. Implementare manifest, puntatore, checkpoint e artefatti. Adattare `request` e [filegnos_inventory.py](../filegnos_inventory.py) | R01, R06–R08, S01. Il caso locale funziona con API v1 e Redis assente |
| SM3 · processi | Integrare `run_phase`, `service`, `job`, [service_runtime.py](../service_runtime.py), [opencode_client.py](../opencode_client.py) e [supervision.py](../supervision.py) con prenotazione, handshake e controllo della sessione | A10–A13, S02–S05. Nessun doppio lancio, tentativi preservati |
| SM4 · verifica e Git | Separare in `check_stage` e `commit_result` attestazione del candidato, esecuzione dei checks e riconciliazione del commit | A14–A17, A21. Unica decisione finale anche con `commit_paths` vuoto |
| SM5 · interfaccia e rilascio | Esporre la CLI di ripresa soltanto dopo SM1–SM4. Aggiornare [install_state.py](../install_state.py), lista dei moduli, installazione, guida e test su package installato | A18–A20, S06–S09. Nuova installazione e aggiornamento conservano le funzionalità di master |
| SM6 · Redis | Aggiungere un adattatore opzionale isolato, proiezione ricostruibile e notifiche. Abilitare il coordinamento con lease solo dopo le prove di perdita del servizio | R01–R08, S10. Nessuna dipendenza Redis nel percorso locale |
| SM7 · catalogo facoltativo | Solo se serve ricerca fra run, esportare i metadati consentiti dopo la pubblicazione. Provare FG4 | F04, S07. Un errore di esportazione lascia intatto il checkpoint |

**Dipendenze.** FG1 e FG2 possono procedere in parallelo a SM1–SM5. La prima consegna è la ripresa locale completa. Segue Redis per interfacce e processi concorrenti. FG3 e FG4 restano indipendenti dalla ripresa. Nessun aggiornamento della wheel è necessario per iniziare.

### Collegamento fra i due repository

1. **Rilevare le capacità.** La [wheel inclusa 0.2.0](../filegnos_setup.py#L16-L21) espone `engines` e omette `capabilities.database`. [Filegnos master](https://github.com/chirale/filegnos/blob/master/filegnos/ipc.py#L248-L261) espone anche `database`. Interrogare il servizio effettivo, conservare l’adattatore per servizi v1 precedenti senza `engines` e rispettare i controlli di identità del DB richiesti dal setup. Se in futuro occorre una nuova wheel, aggiornare insieme versione, digest, controlli di installazione e test di compatibilità.
2. **Congelare la scelta.** Mantenere il confronto di insieme delle radici e generazioni prima e dopo l’inventario paginato. Scartare l’inventario incoerente. Nel manifest registrare per ogni profilo e fallback la configurazione risolta senza segreti, l’alias, il motore, i percorsi e l’identità verificabile delle risorse locali. Annotare radice e generazione come provenienza. Per i file locali confrontare i metadati di `current_file` e fissare un digest dei contenuti richiesti, inclusi i frammenti dei pesi. Per modelli esposti solo con un ID dichiarare il limite di verifica e bloccare sostituzioni non accertabili.
3. **Verificare al momento dell’uso.** Prima di una vera inferenza verificare servizio, copertura pertinente, risorse dell’alias che sta per partire e credenziali correnti. Una nuova scansione senza differenze rilevanti lascia valida la scelta. Una risorsa mancante, sostituita o non verificabile blocca quel lancio con diagnosi. Non riassegnare automaticamente i ruoli, non consumare un tentativo per un prerequisito mancante. Un fallback si controlla quando la policy lo seleziona.
4. **Separare setup e ripresa.** [setup_index.py](../setup_index.py) conserva le scansioni locali autorizzate. Durante la ripresa evitare scansioni, arricchimenti e scritture dirette nel DB. L’ispezione e la restituzione del risultato storico funzionano anche senza il servizio. Per i checks richiedere le sole dipendenze dichiarate dalla suite.
5. **Limitare l’esportazione.** Se abilitata, scrivere atomicamente copie minime in una radice autorizzata, separata da clone, run e radici già indicizzate. Usare una lista chiusa di campi, ad esempio ID opaco, tipo di artefatto, generazione e digest. Escludere link verso dati privati, prompt, diff, log, segreti e temporanei. Nessun evento dell’indice genera a sua volta un checkpoint. Ricostruire l’esportazione dai soli dati pubblicati.

## 4. Protocollo locale di SMoA

### Comandi proposti

| Comando | Comportamento |
| --- | --- |
| `smoa resume RUN_DIR --dry-run` | Legge versione, baseline, ultimo confine valido, incertezze e prossima azione. Nessun lock, rinnovo, scrittura, bootstrap, avvio di servizi o arresto di processi |
| `smoa resume RUN_DIR` | Verifica, acquisisce l’esclusiva per le operazioni mutanti e prosegue dal primo passo senza ricevuta valida. Mantiene cicli, richiesta e profili risolti |
| `smoa resume RUN_DIR --retry-interrupted-phase` | Autorizza un nuovo tentativo di Maker con esito precedente incerto, dopo revisione, riconciliazione dei processi e del clone, entro il budget residuo |
| `smoa resume RUN_DIR --retry-checks` | Con blocco dovuto ai checks, candidato e contratto invariati, ripete l’intera suite con un nuovo ID. Conserva il fallimento e il risultato Maker |

Instradare l’ispezione e la lettura di `completed` prima del bootstrap Filegnos e Metal della CLI. Leggere `CURRENT.md` prima e dopo l’ispezione. Se cambia o la vista è incompleta, segnalarlo e ripetere le verifiche sotto lock prima di agire. I flag di retry lasciano intatti i blocchi di integrità, versione e proprietà. Vietare scorciatoie per saltare checks, modificare cicli o forzare il completamento.

Per `demo` mantenere porte e profili simulati, ripristinare l’ambiente di test nel nuovo processo e verificare la disponibilità delle porte. Un tentativo di fase consumato esaurisce il budget di `demo`. Restano possibili la sola ispezione e le transizioni che non richiedono un nuovo tentativo di quella fase.

### File e compatibilità

Usare una directory privata locale, con il registro fuori dal clone `RUN_DIR/repo/`.

| Percorso dentro `RUN_DIR` | Contratto |
| --- | --- |
| `MANIFEST.md` | Immutabile. Protocollo, schema, build, run, modalità, host, clone, baseline, richiesta, sequenza, profili, fallback, checks ordinati e timeout, retry, review e `commit_paths` |
| `CURRENT.md` | Unico puntatore pubblicato. Contiene run, generazione, percorso relativo e digest del checkpoint |
| `checkpoints/00000001-<id>.md` | Snapshot immutabile con generazione, predecessore e digest, attivazione, stato, fasi convalidate, operazione, budget, avvio, processi, pulizia e ricevute |
| `artifacts/<operation-id>/` | Report, diff, file nuovi, decisioni umane, impronte del candidato e ricevute. Separare le verifiche per `validation_id` |
| `progress.md`, `status.json`, `events.jsonl` e copie di cortesia | Viste e diagnostica. Per costruire i prompt, `request` legge gli artefatti verificati della catena, inclusi esiti dei checks precedenti e decisione I2 |

In manifest, puntatore e checkpoint usare un solo blocco JSON delimitato da marker di protocollo. Validare schema, tipi, campi obbligatori, digest, appartenenza alla run e percorsi confinati senza fughe tramite symlink. Rifiutare chiavi o marker duplicati e numeri non finiti. La prosa è libera. Legare la catena al digest del manifest. Una configurazione esterna modificata si segnala, mantenendo valido il contratto congelato. Cambiare richiesta, cicli o checks richiede una nuova run.

Versionare il formato nativo separatamente dal [registro del ramo Temporal](https://github.com/chirale/smoa/blob/experiment/temporal-lean/smoa_temporal/runtime.py#L302-L330), dove `CURRENT.md` ha un altro significato. Per un aggiornamento compatibile validare lo snapshot con fixture di versioni precedenti. Per una versione incompatibile richiedere una migrazione esplicita, su copia verificabile e con originale conservato, oppure bloccare indicando la versione richiesta. Niente replay delle inferenze o importazione implicita di vecchi log.

### Pubblicazione di una transizione

1. Sotto lock controllare attivazione, operazione, generazione e digest attesi. Alla creazione pubblicare manifest e checkpoint iniziale prima di effetti esterni. Una directory inizializzata a metà richiede diagnosi.
2. Rendere durevoli i file del clone interessati e gli artefatti referenziati. Per i nuovi documenti usare temporanei sullo stesso filesystem, `fsync`, rename atomico e sincronizzazione delle directory. Pubblicare così anche il nuovo checkpoint immutabile con ID univoco e digest del predecessore.
3. Preparare e sincronizzare il nuovo `CURRENT.md`. Ricontrollare il predecessore sotto lo stesso lock, sostituire atomicamente il puntatore e sincronizzare la directory. **Questo passaggio pubblica insieme la decisione e i riferimenti alle prove.** Un errore di sincronizzazione rende incerto l’esito e sospende gli effetti successivi.
4. Aggiornare le viste locali, Redis se abilitato ed eventuali esportazioni solo dopo la pubblicazione. Un loro errore lascia intatto il checkpoint. Per ogni ripartenza verificare puntatore, catena, prove, processi e Git prima di riprendere.

I file scritti prima del cambio di puntatore possono rimanere orfani. Non promuoverli in base a timestamp o numero progressivo e non sovrascriverli alla prossima pubblicazione. Un effetto esterno potrebbe già essere avvenuto. Se la catena è corrotta o manca una prova referenziata, bloccare.

### Avvio, sessioni e tentativi

1. **Acquisire l’esclusiva nell’esecutore.** Per i motori reali acquisire prima il lock utente condiviso con `serve` e poi quello della run sul percorso canonico. Conservare l’isolamento della simulazione e l’esclusiva sulla singola demo. Registrare un token monotono di attivazione sul disco. Impedire a un processo precedente di pubblicare anche se torna attivo.
2. **Prenotare prima di avviare.** Salvare `run_id`, fase, `operation_id`, profilo, digest degli input e del candidato iniziale, numero del tentativo, posizione nella policy, riduzioni e budget residuo. Un launcher attende il via libera finché intenzione e identità del processo sono durevoli. Tenere traccia di host, boot, PID, PGID e identità di avvio anche per client e checks. Un solo PID o una porta occupata non autorizzano un arresto.
3. **Correlare la sessione.** Estendere `event_info` e `watch` per consegnare al writer il primo `sessionID` valido osservato su una riga NDJSON completa. Associarlo una sola volta all’operazione. Conservare i controlli finali di `parse` e `method.validate`. ID misti o malformati invalidano l’esito. L’ID è facoltativo, segnala una sessione osservata e da solo non attesta il successo. Il prompt potrebbe essere già partito anche senza ID. Evitare riagganci per titolo. `retry` e `background_wait` restano notifiche.
4. **Riconciliare.** Controllare gruppo di processi, evidenze di sessione disponibili e stato Git. Mantenere timeout, limiti totali, gestione termica e arresto dei processi verificati. Bloccare con proprietario ambiguo. Solo un risultato completo, validato e associato a un’operazione con pulizia verificata permette di avanzare.
5. **Distinguere riconsegna e retry.** Una richiesta ripetuta per lo stesso `operation_id` restituisce la ricevuta esistente oppure avvia la riconciliazione, senza ulteriori addebiti o invii. Un nuovo tentativo autorizzato usa un nuovo ID e una nuova sessione. La prenotazione consuma budget anche in caso di crash. Se restano zero tentativi e non esiste un risultato convalidato, bloccare la fase. Conservare separatamente il contatore e lo slot, perché `prompt_too_large` può saltare all’ultimo fallback distinto. Senza alternativa fermarsi. Per `context_limit` e `output_limit` conservare le riduzioni. Un errore classificato e registrato dopo la pulizia segue la policy di master e conserva le modifiche parziali di Maker. Un’interruzione senza esito segue la tabella sotto.

### Decisione dopo un’interruzione

Per ogni ciclo eseguire Investigator, Planner, Maker e poi `checks_pending`, `checking`, `checks_recorded`. Con `review_second` inserire la decisione umana tra I2 e P2. Avanzare al ciclo seguente solo dopo una verifica completa del candidato precedente.

| Confine osservato | Azione |
| --- | --- |
| Provisioning interrotto | Verificare clone temporaneo e baseline già fissata. Finire la pubblicazione solo se identificabile, altrimenti bloccare |
| I o P interrotta | Verificare input e clone invariati, terminare la pulizia e aprire una nuova sessione solo entro budget |
| `awaiting_review` dopo I2 | Salvare l’attesa prima della domanda. EOF o terminale assente mantengono l’attesa. Registrare anche la delega a nota vuota. Riutilizzare la decisione già pubblicata |
| Maker avviato o forse avviato, esito incerto | `needs_review`, preservare clone e modifiche. Anche un clone invariato può nascondere effetti esterni. Nessun reinvio automatico |
| Maker con ricevuta valida, checks mancanti o interrotti | Dopo pulizia eseguire la suite intera, senza richiamare il modello |
| Checks intermedi completi con exit negativi | Trasmettere gli esiti all’Investigator seguente entro i cicli autorizzati. Conservare il candidato storico M1 anche se M2 lo cambia |
| Checks finali falliti | `blocked`, nessun altro ciclo o commit. Consentire il retry esplicito dei soli checks sullo stesso candidato |
| Tutte le fasi presenti, finalizzazione incompleta | Verificare l’eventuale commit. Richiedere checks finali nella nuova attivazione, anche a parità di contenuto |
| `completed` coerente | Restituire il risultato storico senza inferenze, verifiche della suite o nuovi commit |
| Clone, riferimento o artefatto divergente | Segnalare divergenza e bloccare l’uso operativo del risultato. Nessun reset, rebase o nuovo clone automatico |

### Checks e commit

Un report Maker o un evento `checks` con zero errori sono insufficienti. In [check_stage](../smoa.py#L388-L410) l’evento precede la verifica delle modifiche introdotte dai test. Registrare una ricevuta solo dopo aver verificato tutti i punti seguenti.

- Lista di checks non vuota, comandi nell’ordine previsto, ID della suite e versione del runner. Associare run, ciclo, tentativo Maker, `validation_id` e attivazione.
- Baseline, HEAD e ref attesi distinti, impronta del candidato prima e dopo. Coprire indice, percorsi, byte, tipo, mode, aggiunte e rimozioni, symlink, binari, file non tracciati, script e input ignorati o esterni dichiarati. Distinguere le cache. Un clone modificato da Maker è valido se corrisponde all’impronta.
- Esito di ogni comando, uscita, timeout, stdout e stderr isolati per validazione e prova di processi terminati. Suite assente, interrotta, scaduta o mutante non autorizza il successo. Ripetere solo checks progettati per essere rieseguibili. Se servono criteri indipendenti, mantenere il banco di prova fuori dal clone modificabile.

Un unico percorso di finalizzazione richiede tutti i cicli e l’ultima suite superata nella stessa attivazione prima di `completed` o di un nuovo commit. Con `commit_paths` vuoto o senza cambiamenti registrare la ragione dell’assenza di commit. Altrimenti operare soltanto nel clone privato.

1. Verificare i percorsi autorizzati e costruire il tree tramite indice temporaneo. Bloccare modifiche fuori perimetro, hook, filtri e conversioni incompatibili con i byte verificati. Eseguire i controlli richiesti in modo esplicito.
2. Preparare l’oggetto con `git commit-tree` e sincronizzarlo. Salvare `commit_pending` con ref, parent, tree, OID, identità dell’indice originale e di quello previsto. Riverificare candidato, indice e ref. Usare `git update-ref` confrontando il parent atteso. Riconciliare l’indice reale sotto lock solo se coincide con lo stato iniziale o atteso, preservando il worktree. Sincronizzare e verificare oggetti, ref e indice prima della ricevuta.
3. Al riavvio, se il ref punta ancora al parent, richiedere di nuovo i checks prima della pubblicazione. Se punta già all’OID previsto, completare la riconciliazione dell’indice senza creare un secondo commit. Ref o indice estranei e oggetto mancante bloccano. Dopo un crash a commit pubblicato ripetere i checks nel contesto del nuovo HEAD, separando gli esiti pre e post commit. Se falliscono, registrare `blocked_after_commit` con OID conservato. Evitare rollback automatici.

## 5. Redis, frequenza di scrittura e conservazione

Congelare la modalità nel manifest. Il profilo locale è quello iniziale. Il passaggio alla modalità coordinata richiede prove di esclusione e perdita della lease. Nessuna modalità abilita il trasferimento della run su un altro host.

| Modalità proposta | Responsabilità di Redis | Redis assente o lease persa |
| --- | --- | --- |
| `local` | Nessuna. Il supervisore locale usa i lock e il registro su disco | Il lavoro locale prosegue |
| `projection` | Vista di stato e notifiche per lettori esterni, senza assegnazione del lavoro | Segnalare la vista obsoleta e ricostruirla al ritorno del servizio. Il supervisore locale prosegue |
| `coordinated` | Vista, ID pronti, proprietario e lease temporanea | Sospendere nuovi lanci e finalizzazione. Tenere i lock locali, mettere in sicurezza i figli e salvare le prove locali disponibili. Riconciliare e riacquisire prima di ripartire, senza passaggio automatico a `local` |

- **Aggiornamento condizionato.** Usare chiavi distinte per vista, pronti e lease della run. Pubblicare ID, generazione, digest e token, tenendo fuori segreti, prompt e contenuto dei log. Con un client mantenuto usare uno script breve che verifica prima tutte le precondizioni o `WATCH/MULTI/EXEC` con controllo dell’esito. Confrontare generazione e digest precedenti, run e token. Rinnovo e rilascio della lease richiedono lo stesso proprietario. Verificare il token anche localmente prima di ogni azione. La scadenza della lease lascia aperta la possibilità di processi vivi.
- **Ricostruzione.** Con vista assente o arretrata ricostruire da `CURRENT.md` verificato. Se la risposta a un aggiornamento è persa, riconoscere la stessa coppia generazione e digest. Se la vista è avanti o diversa, sospendere le assegnazioni Redis, diagnosticare e riallineare sotto lock. Tenere separata la lease attiva, mai sovrascriverla con il ripristino della vista. Una notifica può perdersi o duplicarsi. Il ripristino in sé non modifica il budget e non esegue inferenze.
- **Costo a riposo.** Risvegliare il supervisore su eventi di processo, decisioni, notifiche e scadenze. Prevedere una riconciliazione periodica con intervallo crescente e limite superiore. Tenere separati i timer di sicurezza. Scrivere checkpoint solo se cambia lo stato utile alla ripresa, escludendo dal confronto orologio, metriche, heartbeat e rinnovi. Limitare frequenza e dimensione della diagnostica.
- **Conservazione.** Proteggere manifest, catena pubblicata, prove referenziate e clone con permessi privati e backup coerente. Rimuovere solo viste ricostruibili, log diagnostici non referenziati e temporanei accertati come orfani sotto lock dopo riconciliazione. Uno spazio insufficiente per le prove blocca l’avanzamento. RDB e AOF riducono i tempi di recupero della vista. L’opzione `appendfsync everysec` può perdere scritture recenti. Nessun meccanismo Redis offre una transazione unica con i file e Git.

Il limite della garanzia è l’ultimo checkpoint durevole verificabile. Validare le primitive del filesystem locale su macOS e Linux. Ripristinare un backup può lasciare effetti esterni più recenti. Verificarli prima di agire. Il protocollo non garantisce esecuzione unica di comandi arbitrari, isolamento da processi ostili dello stesso utente o recupero di ogni token in volo.

## 6. Matrice di accettazione

I casi F coprono Filegnos, i casi S l’integrazione gestita da SMoA. Restano obbligatori i casi A e R del [piano precedente](https://github.com/chirale/smoa/blob/experiment/temporal-lean/docs/REDIS_MARKDOWN_PLAN.md#L173-L214) per i percorsi a cui si applicano. Le prove relative a capacità successive vanno superate prima di abilitarle.

### Filegnos

| ID | Scenario | Esito obbligatorio |
| --- | --- | --- |
| F01 | Client in sola lettura con metodi e campi opzionali, pagine piccole, radice incompleta o esclusa | Risposte verificabili, nessuna scrittura richiesta al client, copertura e limiti espliciti |
| F02 | Nuova scansione senza modifiche, scansione di una sottodirectory e aggiunta di una radice superiore | Generazione attribuita alla radice proprietaria, insieme delle radici aggiornato e nessuna promessa di equivalenza tra generazione e contenuti |
| F03 | Lettori durante scansione, arricchimento e contesa sul writer | Ogni query osserva dati confermati o un errore esplicito. Riprodurre il cambio di metadati senza aumento della generazione. Se FG3 è disponibile, la revisione rileva la differenza |
| F04 | Catalogo opzionale rimosso e reindicizzato | Solo i metadati autorizzati sono presenti. Nessuna lettura della run privata attraverso l’esportazione |

### SMoA e integrazione

| ID | Scenario | Esito obbligatorio |
| --- | --- | --- |
| S01 | Dopo M1 eliminare la vista Redis di test e ricostruire l’indice Filegnos, anche con uguale generazione numerica | Ripresa dai checks o da I2 secondo le ricevute. Zero invii aggiuntivi di M1. Modello sostituito allo stesso percorso blocca il prossimo uso. Una scansione innocua lascia validi profilo e budget |
| S02 | Arresto subito prima o dopo la prima riga con `sessionID`, anche con modifica parziale del clone | Preservare la correlazione quando pubblicata. Esito incerto di Maker in `needs_review` in entrambi i casi. Nessun reinvio per assenza dell’ID |
| S03 | Eventi con ID assente, misto, malformato, ripetuto e notifiche di attesa | ID assente ammesso a risultato altrimenti valido. ID misti o malformati respinti. Stesso ID scritto una volta. Nessun falso progresso |
| S04 | Riconsegna, retry classificato, `prompt_too_large` con e senza fallback e crash dopo riduzione | Stessa operazione deduplicata, nuovo tentativo con nuovo ID. Slot e budget preservati, senza riciclare posizioni saltate. Nessun retry di fase in demo |
| S05 | Diecimila notifiche identiche durante una review, rinnovi e perdita di una notifica reale | Zero checkpoint aggiuntivi a stato invariato. La riconciliazione periodica rileva il cambiamento perso entro la scadenza configurata |
| S06 | Aggiornamento con run sospesa dopo I2, schema precedente e directory del ramo Temporal | Conservare decisione e input nel caso compatibile. Migrazione esplicita o blocco negli altri casi, senza inferenze |
| S07 | Pulizia della diagnostica, catalogo disabilitato o indisponibile, modifica delle copie di cortesia | Nessuna prova referenziata persa. Stessi input ai prompt e identica decisione di ripresa |
| S08 | Wheel inclusa, checkout Filegnos master, servizio v1 senza `engines`, radici mutate fra pagine, servizio assente | Adattatore compatibile, inventario misto scartato, nessuna scansione automatica. Dry-run, storico e demo indipendenti. Blocco mirato dell’inferenza reale se mancano prerequisiti |
| S09 | Nuova installazione e aggiornamento, demo riaperta in altro processo, run reale con calibrazione e review | Moduli presenti nel pacchetto, ambiente simulato ripristinato, nessuna nuova assegnazione o calibrazione, porte occupate segnalate |
| S10 | Interrompere Redis nelle tre modalità con motore avviato | `local` prosegue, `projection` segnala ritardo e recupera, `coordinated` sospende nuovi lanci e finalizzazione fino alla riconciliazione. Mai due writer |

### SMoA · regressioni sul protocollo e su Git

| ID | Scenario | Esito obbligatorio |
| --- | --- | --- |
| A01 | Tutte le fasi marcate concluse, ricevuta finale assente/fallita, check reale che fallisce | Suite eseguita oppure blocco, nessun nuovo commit o completamento |
| A02 | Crash dopo la pubblicazione del report Maker con ricevuta valida e prima del primo check | Al riavvio eseguire tutti i checks senza ripetere Maker |
| A03 | Crash dopo ciascun check, compreso l’ultimo, prima della ricevuta valida | Suite intera rieseguita, nessun risultato parziale promosso |
| A04 | Check exit 0 che modifica codice, file nuovo, binario o indice | Blocco anche se esiste evento checks `failed=0` |
| A05 | Timeout, errore spawn, risultato assente, checks vuoti/assenti/null o di tipo errato | Mai trattati come successo |
| A06 | Candidato, script di test o input dichiarato cambiato dopo la verifica a parità di argv | Vecchia ricevuta rifiutata, nessun nuovo commit o completamento |
| A07 | Config originale cambia cicli, checks o `commit_paths` | Contratto congelato conservato e differenza segnalata, niente override |
| A08 | `CURRENT.md`/checkpoint incompleto, JSON ambiguo, schema ignoto, ricevuta di altra run o artefatto mancante. Redis o status indicano falsamente il completamento | Blocco. La prosa Markdown, le proiezioni Redis, le esportazioni e i nomi dei file non autorizzano l’avanzamento |
| A09 | Checks negativi dopo M1 corretti con M2 oppure checks finali falliti | Primo caso prosegue e verifica, secondo blocca senza ciclo aggiunto |
| A10 | Ripetuti `SIGKILL` prima/dopo prenotazione tentativo e fallback | Budget non si azzera e resta limitato |
| A11 | Maker interrotto con modifica parziale | Clone preservato, nessun rilancio cieco, retry esplicito entro budget e checks successivi |
| A12 | Due resume, alias symlink della stessa run, serve/run concorrente | Un solo proprietario, nessun doppio engine/client/check |
| A13 | Processo superstite, PID riusato, porta di estraneo, crash nel launcher handshake | Nessun processo estraneo interrotto, nessun avvio concorrente, blocco se incerto |
| A14 | Crash prima/dopo oggetto commit, intento, CAS e ricevuta | Un solo commit riconosciuto, blocco se il ref è inatteso, niente duplicati |
| A15 | Tree, indice o ref cambia tra verifica e commit, oppure interviene un hook o filtro mutante | Blocco prima di pubblicare il commit |
| A16 | Commit già pubblicato, crash, recheck postcommit fallisce | `blocked_after_commit` con OID preservato, nessun rollback/secondo commit |
| A17 | `commit_paths` vuoto | `completed` richiede comunque checks finali |
| A18 | Review I2 con crash prima/dopo decisione, nota vuota, EOF | Review non saltata, decisione durevole applicata senza duplicazioni |
| A19 | Run `completed` intatta oppure clone cambiato successivamente | Nessun effetto nel primo caso. Nel secondo segnalare la divergenza e impedire il riuso operativo del successo |
| A20 | Origine avanza, package aggiornato, disco pieno, fsync/rename/CAS falliscono | Nessun rebase implicito, incompatibilità esplicita, nessun avanzamento senza durabilità canonica |
| A21 | Ricevuta finale valida nella precedente attivazione, clone/contratto immutati, crash prima del commit o del completamento. Un comando controllato passa al primo avvio e fallisce al secondo | La ripresa riesegue i checks e impedisce un nuovo commit o completamento, anche senza variazioni rilevabili degli input dichiarati |

### SMoA · Redis e Markdown

| ID | Scenario Redis/Markdown | Esito obbligatorio |
| --- | --- | --- |
| R01 | Crash prima/dopo fsync/rename di artefatti, checkpoint e `CURRENT.md`, poi prima/dopo CAS Redis | Solo `CURRENT.md` valido decide il progresso, orfani mai promossi |
| R02 | Redis vuoto, AOF troncato o restore RDB precedente, anche con operazione locale già eseguita | Ricostruzione fedele dal canonico, nessun tentativo rimborsato, effetto duplicato o successo aggiunto |
| R03 | Redis più avanzato o falso `completed`, Markdown precedente/fallito | Assegnazioni da Redis sospese, checks preservati, riallineamento dalla fonte verificata |
| R04 | Lease scade durante engine attivo, Redis restart, vecchio worker ritorna | Lock locale e proprietà verificati, token obsoleto respinto e nessuna sovrapposizione |
| R05 | Risposta persa dopo CAS Redis riuscita, notifica duplicata o richiesta con lo stesso `operation_id` | Stessa generazione/risultato riconosciuti, nessun nuovo tentativo |
| R06 | `CURRENT.md` corrotto, generazioni/digest contraddittori nella catena canonica, blocchi/chiavi JSON duplicati, modifica solo prosa `progress.md` | Ambiguità canoniche bloccano, prosa e file orfani non cambiano la decisione |
| R07 | Backup Markdown/clone non coerente o ripristinato indietro rispetto a Git/processi | Riconciliazione o blocco, nessuna ripetizione automatica delle azioni già svolte |
| R08 | Dry-run con Redis offline e writer locale attivo | Nessuna scrittura, lease o ricostruzione, vista coerente oppure diagnosi di ispezione incompleta |

### Come eseguire le prove

Usare servizi e client OpenCode simulati, barriere con pipe ai confini delle operazioni, arresti reali del supervisore e riavvio in un altro processo. Iniettare errori prima e dopo scritture, sincronizzazioni e azioni esterne. Verificare i comandi effettivamente lanciati con un registro indipendente. Misurare inferenze duplicate, falsi completamenti, interventi umani, tempo di recupero, checkpoint scritti, spazio occupato e CPU a riposo.

Eseguire le regressioni di [recovery](../test/test_recovery.py), [cicli](../test/test_cycles.py), [SMoA](../test/test_smoa.py), [servizi](../test/test_service_runtime.py), [inventario](../test/test_portable_inventory.py), [bootstrap](../test/test_filegnos_bootstrap.py) e packaging. Provare filesystem, lock e processi su Linux e macOS, poi arresto e riavvio dei motori reali su Metal. Affiancare ai test con `SIGKILL` prove di errore dello storage per valutare la durabilità.

## 7. Quando riesaminare Temporal

Riaprire il confronto se servono più host, assegnazione centralizzata, attese lunghe o approvazioni tra operatori diversi. Confrontare lo stesso flusso IPM a parità di modelli, fallback, checks e requisiti di recupero. Anche con Temporal rimangono da verificare gli effetti su Git, le sessioni e i processi locali. Tenere separati i due formati e un solo responsabile dell’avanzamento per run.

- [Confronto con Temporal self-hosted e requisiti di prova nella proposta precedente](https://github.com/chirale/smoa/blob/experiment/temporal-lean/docs/REDIS_MARKDOWN_PLAN.md#L216-L249)
- [Persistenza e limiti AOF di Redis](https://github.com/redis/docs/blob/4233ea4cfc4b81081243da27aac04a8ac6070e7b/content/operate/oss_and_stack/management/persistence.md)
- [Lease e limiti dei lock distribuiti](https://github.com/redis/docs/blob/4233ea4cfc4b81081243da27aac04a8ac6070e7b/content/develop/clients/patterns/distributed-locks.md)
- [Transazioni Redis e aggiornamenti condizionati](https://github.com/redis/docs/blob/4233ea4cfc4b81081243da27aac04a8ac6070e7b/content/develop/using-commands/transactions.md)
