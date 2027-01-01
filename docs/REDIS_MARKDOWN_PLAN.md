# Piano Redis + Markdown per la ripresa persistente di SMoA

Proposta del 1 gennaio 2027, basata su SMoA `3bf17c3d054e4d8356b0e3acbc5487f3cfacf53585c794c84c865deab2125fd7`. Questo documento aggiorna la proposta principale; Redis non è implementato qui. La variante ridotta Temporal nel branch dedicato è un esperimento separato e non certifica questo protocollo. I test qui descritti sono criteri da realizzare, non nuovi test già superati.

**Decisione proposta.** Redis coordina l’esecuzione e mantiene una vista materializzata interrogabile; documenti Markdown strutturati, versionati e sincronizzati sul disco locale sono la fonte durevole del progresso. Nessuna autorità SQLite. Un solo writer per run, lock locali e aggiornamenti condizionati per generazione. Temporal Server self-hosted resta una variante distinta per più host, code e attese durature; le regole su checks, artefatti, processi e Git restano comuni.

**Perimetro v1.** Riprendere run nuove, create con il nuovo protocollo, sulla stessa macchina e nello stesso clone. Supportare run e demo; non riprendere calibrazione, benchmark o probe. Conservare numero di cicli, richiesta, assegnazioni, fallback, checks e autorizzazione al commit. Niente migrazione automatica delle vecchie directory: status e log attuali non contengono prove sufficienti. Niente trasferimento automatico del clone a un altro host, rollback di effetti esterni o garanzia di esecuzione unica dei comandi arbitrari.

1. **Contratto di correttezza**

   - Un report Maker presente non autorizza né il ciclo successivo né il completamento: occorre una registrazione completa dei checks per quel candidato.
   - Una registrazione dei checks valida attesta che tutti i comandi previsti sono terminati, gli esiti sono raccolti, gli artefatti sono durevoli, i processi sono fermi e gli input controllati non sono cambiati durante le verifiche.
   - Per un ciclo intermedio il verdetto può essere negativo: alimenta l'Investigator seguente. Per l'ultimo ciclo tutti i checks devono riuscire.
   - Nessun dato assente, timeout, risultato parziale o esito sconosciuto è successo. La lista dei checks deve essere non vuota.
   - `completed` richiede tutti i cicli autorizzati, artefatti coerenti, checks finali validi per l'output corrente e finalizzazione riconciliata.
   - Un nuovo commit richiede la stessa prova, più autorizzazione dei percorsi e identità esatta del tree da pubblicare.
   - Ogni riattivazione di una run non ancora conclusa richiede checks finali nella nuova attivazione prima della nuova decisione di completamento. Le prove storiche restano consultabili.
   - I tentativi consumati e le riduzioni di contesto non si azzerano con il riavvio. I fallimenti finali non aggiungono cicli.
   - Una run già conclusa e integra è una lettura idempotente: nessun modello, check o commit aggiuntivo; il risultato mostrato è quello storico.
   - Queste garanzie coprono il protocollo di esecuzione. Non certificano la completezza semantica dei test e non sostituiscono una sandbox OS.

2. **CLI e comportamento dell'operatore**

   Comandi proposti, non ancora disponibili:

   | Comando | Comportamento |
   | --- | --- |
   | `smoa resume RUN_DIR --dry-run` | Ispezione in sola lettura: versione, baseline, ultimo confine valido, processi incerti, azione successiva e blocchi. Nessuna inferenza, bootstrap o cleanup. |
   | `smoa resume RUN_DIR` | Acquisisce lock, riconcilia la run, prosegue dal primo nodo non validato. Non riapre discovery/calibrazione o scelta cicli. |
   | `smoa resume RUN_DIR --retry-interrupted-phase` | Autorizza un nuovo tentativo di Maker con esito precedente incerto, solo dopo riconciliazione dei processi e se resta budget. Preserva il clone e non promette di annullare gli effetti precedenti. |
   | `smoa resume RUN_DIR --retry-checks` | Solo per un blocco dovuto ai checks, candidato e contratto invariati: riesegue tutta la suite con un nuovo identificatore; non rilancia Maker e non cancella la storia del fallimento. |

   Un blocco di integrità, ownership o versione non viene superato da questi flag. Non introdurre `--skip-checks`, `--force-complete` o override dei cicli al resume.

   Il dry-run legge soltanto manifest, puntatore corrente, checkpoint e artefatti; può leggere Redis ma non ricostruirlo, acquisire/rinnovare lease o riparare file. Legge il puntatore prima e dopo l’ispezione e verifica che la generazione non cambi. Se un writer attivo o dati incompleti impediscono una vista coerente, mostra ispezione incompleta/riconciliazione necessaria; il rapporto non autorizza un successivo resume.

   La configurazione efficace è quella congelata nella run: cambiamenti al file originale non si applicano automaticamente e vengono segnalati. Per cambiare richiesta, checks o cicli serve una nuova run. Credenziali e disponibilità dei profili si verificano al runtime senza salvare valori segreti.

   Con review dopo I2, salvare lo stato di attesa prima di chiedere input e registrare anche l'approvazione senza nota. EOF o assenza di terminale lasciano la run in attesa; non equivalgono a delega.

3. **Markdown canonico, Redis ricostruibile e ordine di pubblicazione**

   La verità durevole della singola run risiede fuori da `repo/`, in una directory privata sul filesystem locale:

   ```text
   RUN_DIR/
     MANIFEST.md                 # contratto immutabile
     CURRENT.md                  # puntatore canonico all'ultima generazione pubblicata
     checkpoints/00000001-<id>.md # checkpoint immutabili con ID univoco
     artifacts/<operation-id>/   # report, manifest del candidato, ricevute, log
     progress.md                 # vista umana ricostruibile, non autorevole
   ```

   Markdown è il contenitore leggibile, non un formato libero da interpretare con un modello. `MANIFEST.md`, `CURRENT.md` e ogni checkpoint contengono esattamente un blocco JSON delimitato da marker di protocollo, con schema/versione e campi obbligatori. Parsing rigoroso con `json` della libreria standard: rifiutare marker duplicati, chiavi duplicate, tipi errati, numeri non finiti e riferimenti fuori dalla run. Titoli, checklist e prosa fuori dal blocco non fanno avanzare lo stato. Un `progress.md` con «completato» non è una ricevuta. I digest coprono i payload canonici e gli artefatti referenziati.

   Il manifest congela run ID, schema/protocollo/build, host, baseline e identità clone, richiesta, sequenza risolta, profili/fallback, checks ordinati e timeout, retry policy, review e commit_paths. Ogni checkpoint conserva generazione, riferimento/digest del predecessore, attivazione, stato, prefisso valido, tentativi consumati e riduzioni, operation ID, launch intent, ownership, cleanup e riferimenti alle ricevute. Gli artefatti già usati non si sovrascrivono.

   `CURRENT.md` identifica run, generazione, path e digest del checkpoint canonico. **Solo una generazione raggiungibile da questo puntatore valido è pubblicata.** Non scegliere il file dal numero più alto, dal timestamp o dalla parola “success”. Checkpoint rimasti orfani non attestano successo e non si sovrascrivono: un nuovo tentativo di pubblicazione usa un nuovo ID, anche se parte dalla stessa generazione canonica. La catena pubblicata ammette un solo successore per generazione. Puntatore assente/corrotto o catena incoerente richiedono blocco e riconciliazione esplicita, non recupero ottimistico.

   Ordine obbligatorio per una transizione, sotto lock locale della run:

   1. Leggere e verificare `CURRENT.md`; confrontare generazione e digest con quelli attesi. Il confronto condizionato e la sostituzione del file sono protetti dallo stesso lock: un semplice rename non è da solo una CAS.
   2. Scrivere gli artefatti immutabili in file temporanei sullo stesso filesystem, `fsync` dei file, rename atomico e sincronizzazione delle directory interessate.
   3. Scrivere e sincronizzare il nuovo checkpoint Markdown immutabile con riferimenti agli artefatti e al predecessore; pubblicarlo con rename e sincronizzare la directory.
   4. Scrivere il nuovo `CURRENT.md` temporaneo, sincronizzarlo, ricontrollare la generazione attesa sotto lock, sostituirlo atomicamente e sincronizzare la directory. Questo è il confine durevole di pubblicazione. In caso di errore di sincronizzazione l’esito è incerto: nessun effetto successivo, riconciliare al restart.
   5. Solo dopo, aggiornare Redis mediante una CAS che confronti run ID, generazione/digest precedenti e token di ownership. Registrare la nuova vista e, se serve, una notifica. Rigenerare `progress.md`, `status.json` ed eventi di comodo. Un errore Redis non annulla un checkpoint già durevole e non autorizza altri effetti.

   Redis mantiene chiavi di run per generazione/digest correnti, stato, coda delle operazioni pronte, owner e lease con scadenza. I payload operativi contengono identificatori, non copie indipendenti delle prove. Per il client usare una libreria Redis mantenuta; per la CAS una breve operazione atomica server-side con tutte le precondizioni validate prima delle scritture, oppure WATCH/MULTI/EXEC verificato. Non presumere rollback delle transazioni Redis o atomicità tra Redis e filesystem. Non usare Pub/Sub come registro di completamento.

   Al riavvio acquisire prima i lock locali, verificare `CURRENT.md`, catena e artefatti e riconciliare processi/Git. Redis vuoto, ripristinato da un backup vecchio o meno avanzato viene ricostruito esclusivamente da questi dati. Anche un Redis più avanzato non prevale: sospendere il dispatch, diagnosticare la divergenza e riallineare la proiezione dal checkpoint canonico dopo la riconciliazione. Nessuna ricostruzione consuma/rimborsa tentativi, esegue Maker o inventa un `completed`. Una nuova attivazione incompleta conserva l’obbligo di checks finali nuovi.

   | Crash o perdita | Stato recuperabile e azione |
   | --- | --- |
   | Durante scrittura artefatto o checkpoint, prima di CURRENT | Rimane canonica la generazione precedente; i file nuovi sono orfani |
   | Dopo CURRENT durevole, prima della CAS Redis | La nuova generazione è canonica; Redis viene ricostruito senza rieseguire l’effetto attestato |
   | CAS Redis eseguita, risposta persa | Confrontare generazione/digest: pubblicazione idempotente, nessun nuovo tentativo |
   | Redis/AOF/RDB perduti o ripristinati indietro | Riconciliare risorse e ricostruire la proiezione dai Markdown canonici |
   | Redis dichiara successo ma manca la ricevuta Markdown valida | Non completare; Redis non è una prova |
   | CURRENT o artefatto referenziato corrotto/mancante | Blocco, nessuna promozione automatica di un checkpoint orfano |

   Redis è un servizio aggiuntivo della proposta principale, con backup e monitoraggio propri. RDB e AOF possono ridurre il costo della ricostruzione, ma non sostituiscono il protocollo locale. **AOF `appendfsync everysec` può perdere scritture recenti dopo un guasto; non significa “zero perdite”.** Anche `always` non crea una transazione con i Markdown o Git. La promessa è riprendere dall’ultimo checkpoint durevole verificabile, classificando eventuali operazioni interrotte come incerte; non salvare ogni token o side effect ancora in volo.

   Prevedere permessi privati, filesystem locale supportato, backup coerente di manifest, CURRENT, checkpoint, artefatti e clone. Verificare primitive di sincronizzazione effettive su macOS e Linux; nessuna promessa equivalente per filesystem di rete o hardware che non rispetta la durabilità. Spazio esaurito, errori I/O, schema/build incompatibili o riferimenti mancanti impediscono l’avanzamento. Ripristinare una copia vecchia può lasciare effetti esterni più recenti: non riavviare alla cieca. Digest e file privati non sono isolamento da processi malevoli dello stesso utente.

4. **Identità del candidato e ricevuta dei checks**

   Registrare separatamente baseline originale, HEAD/ref atteso e contenuto candidato. Un clone dirty prodotto dal Maker è normale se coincide con il candidato registrato.

   Il manifest del candidato copre path, bytes, tipo, mode, aggiunte/rimozioni e symlink dei file controllati, insieme allo stato rilevante dell'indice. Non basarlo su nomi file, timestamp o un booleano dirty. Includere esplicitamente eventuali input ignorati o esterni necessari ai checks; cache e output generati vanno distinti dagli input.

   Una ricevuta checks contiene almeno:

   | Campo | Scopo |
   | --- | --- |
   | run, ciclo, Maker attempt, validation ID, activation ID | Impedire riuso fra tentativi/run e distinguere nuove verifiche |
   | candidate ID, baseline, HEAD e contesto Git | Legare il risultato al contenuto e al contesto verificati |
   | check specification ID e versione runner | Legare esiti a comandi, ordine, timeout e contratto |
   | risultato per ogni check atteso | Exit code, timeout, completamento, riferimenti stdout/stderr |
   | manifest prima/dopo e cleanup verificato | Rifiutare modifiche inattese ed esiti con processi ancora attivi |
   | verdetto finale della suite | Pass/fail solo dopo validazione di tutti i campi |

   Cambiare lo script test mantenendo lo stesso argv deve essere rilevabile se rientra negli input dichiarati. Un fingerprint non prova che una suite modificata sia ancora adeguata: per criteri di accettazione fidati, mantenere il relativo harness fuori dal clone modificabile.

   I checks devono essere ripetibili: il resume può rieseguirli integralmente. Filegnos, runtime e dipendenze devono essere disponibili; non si promette una fotografia completa dell'ambiente solo tramite Git.

5. **Macchina a stati e ripresa**

   Flusso del ciclo:

   `I → P → M → checks_pending → checking → checks_recorded → prossimo ciclo / gate finale`

   Transizioni aggiuntive: provisioning, awaiting_review, needs_review, blocked, commit_pending, committed, completed.

   | Stato trovato | Azione prevista |
   | --- | --- |
   | Directory parziale senza manifest valido | Blocco esplicito; non creare una nuova run sopra i dati |
   | Provisioning interrotto | Verificare clone temporaneo e baseline fissata, poi terminare pubblicazione oppure bloccare |
   | I/P interrotta | Verificare input e assenza di modifiche inattese; dopo cleanup, nuova sessione entro budget |
   | Maker attivo senza risultato durevole | needs_review; preservare tutto, nessuna ripetizione automatica di azioni arbitrarie |
   | Maker valido, checks assenti | Eseguire la suite |
   | Checks in corso o ricevuta incompleta | Cleanup, poi intera suite dall'inizio |
   | Checks intermedi completi e falliti | Conservare gli esiti e avviare il successivo ciclo già autorizzato |
   | Tutte le fasi concluse, finalizzazione assente | Gate finale obbligatorio; mai un early return basato sull'elenco fasi |
   | Checks finali falliti | blocked, nessun nuovo commit; eventuale retry esplicito degli stessi checks |
   | completed coerente | Restituire risultato storico senza effetti |
   | Clone/ref/artefatti divergenti | Blocco e diagnosi; nessun reset/rebase/reclone automatico |

   Le ricevute intermedie storiche rimangono valide come storia dei rispettivi candidati; non si confronta il candidato M1 con il clone successivamente modificato da M2. Si verificano la catena di dipendenze e il confine corrente.

6. **Processi, esclusione e budget**

   Conservare il lock locale per utente condiviso con `serve`, più il lock locale della run sul percorso canonico. Acquisirli in ordine fisso prima di leggere lo stato autorevole per una ripresa mutante. Redis aggiunge lease/dispatch, ma il suo TTL non sostituisce questi lock: la scadenza non dimostra che un vecchio engine sia fermo e non autorizza un secondo writer locale.

   Prenotare il tentativo prima dell'avvio. Per coprire il crash tra `Popen` e salvataggio PID, introdurre un piccolo launcher con handshake: il comando reale non parte finché ownership e launch intent non sono durevoli. Il runner custodisce il lease delle risorse mentre vivono i processi figli.

   Registrare identità di host/boot, PID/PGID, identità di avvio e operation ID; un PID o una porta, da soli, non autorizzano il kill. Dopo un'interruzione verificare motore, client e checks, non soltanto la porta dell'inferenza. Se la proprietà è ambigua, bloccare.

   Conservare stop/timeout/thermal monitoring di SMoA. Allocare un token di attivazione monotono nel checkpoint canonico prima del dispatch; Redis ne materializza il valore e non lo reinventa con un contatore volatile. Runner e pubblicazione verificano token/operation ID/generazione sotto lock, rifiutando risultati di proprietari precedenti. Rinnovo e rilascio del lease Redis sono condizionati al token atteso. In caso di lease perso o Redis indisponibile, fermare nuovo dispatch e finalizzazione, conservare il lock locale durante cleanup e riconciliazione e salvare l’esito locale durevole quando possibile. Un worker vecchio non può pubblicare dopo un’altra attivazione. Questo fencing protegge le scritture SMoA, non annulla strumenti arbitrari già partiti. Solo processi foreground nel contratto corrente; niente adozione automatica di server estranei o failover multi-host v1.

   Ogni nuovo tentativo semantico consuma il budget persistito; il crash dopo la prenotazione non lo restituisce. Timeout assoluti per tentativo e totale retry restano limitati. Autorizzare un nuovo tentativo Maker non attribuisce idempotenza ai suoi strumenti.

7. **Finalizzazione e commit**

   Un solo percorso comune decide il completamento di `run` e `resume`, anche quando `commit_paths` è vuoto.

   Per il commit automatico proporre un protocollo esatto: verificare scope e tree del candidato; preparare un oggetto commit con parent, metadati e OID noti senza spostare il ref; persistire l'intento con ref/branch atteso, parent e nuovo OID; aggiornare il ref con compare-and-swap; verificare e registrare il risultato. L'implementazione può usare `git commit-tree` e `git update-ref`.

   Questa scelta cambia intenzionalmente la gestione degli hook: i controlli richiesti devono essere checks espliciti, i formatter devono operare prima delle verifiche. Non saltare silenziosamente hook configurati: bloccare l'auto-commit se la loro semantica non è supportata. Gestire esplicitamente anche clean filter e conversioni Git: non attestare bytes diversi da quelli realmente pubblicati.

   Riconciliazione:

   - ref ancora al parent: gate finale nella nuova attivazione, poi pubblicazione;
   - ref all'OID esatto previsto: riconoscere commit già avvenuto; nessun duplicato;
   - ref/branch diverso o oggetto mancante: bloccare, non usare il solo messaggio del commit come prova.

   Dopo un crash postcommit ma prima del completamento, rieseguire la verifica finale nel contesto postcommit. Alcuni test dipendono da HEAD o git diff: registrare questi esiti separatamente. Se falliscono, stato `blocked_after_commit`, OID conservato e messaggio chiaro che il commit locale esiste già. Nessun rollback automatico. La ricevuta precommit rimane prova della decisione storica, non autorizza un nuovo completed.

8. **Sequenza di lavoro e punti d'integrazione**

   | Passo | Intervento previsto | Condizione di chiusura |
   | --- | --- | --- |
   | 1. Contratto e modello | Nuovo modulo per stati/validatori puri; dipendenze da method.py; regressione tutte-fasi-complete/checks-mancanti | Nessuna transizione illegale arriva a completed/commit |
   | 2. Persistenza e proiezione | Nuovo store Markdown rigoroso, writer durevole e adapter Redis/CAS; manifest post-configurazione; packaging dei moduli | CURRENT e artefatti resistono ai crash simulati; Redis ricostruibile senza avanzamento inventato |
   | 3. Runner riconciliabile | run_phase, service/job, supervision; launcher/lease e tentativi persistiti | Nessun overlap o reset del budget dopo restart; processi estranei intatti |
   | 4. Gate e finalizzazione | check_stage strutturato, fingerprint, commit_result riconciliabile; unico executor | Nessun percorso, incluso commit_paths vuoto, salta i checks |
   | 5. CLI resume | Riapertura run senza provision/calibrazione; dry-run, review e retry espliciti | Ripresa dai confini previsti, errori comprensibili, nessun override silenzioso |
   | 6. Qualifica | Suite crash subprocess, integrazione Linux/macOS, documentazione e packaging | Criteri sotto superati e regressioni esistenti verdi prima del rilascio |

   Non rendere pubblico un resume parziale prima del gate e della riconciliazione. Evitare due loop indipendenti per run e resume: entrambi devono pilotare lo stesso esecutore degli stati.

   Punti attuali: smoa.py save:51, request:257, provision:370, check_stage:388, commit_result:411, run_phase:595, run:654, CLI:885; service_runtime.py lock; supervision.py watchdog; install_state.py elenco moduli. Oggi checks viene emesso prima del controllo post-test, e git commit precede la registrazione del suo OID: non riusare quei log come attestazioni.

9. **Matrice di accettazione da implementare**

   | ID | Scenario | Esito obbligatorio |
   | --- | --- | --- |
   | A01 | Tutte le fasi marcate concluse, ricevuta finale assente/fallita, check reale fallente | Suite eseguita oppure blocco; zero nuovo commit, nessun completed |
   | A02 | Crash dopo report Maker e prima primo check | Tutti i checks eseguiti al resume |
   | A03 | Crash dopo ciascun check, compreso ultimo, prima della ricevuta valida | Suite intera rieseguita; nessun risultato parziale promosso |
   | A04 | Check exit 0 che modifica codice, file nuovo, binario o indice | Blocco anche se esiste evento checks failed=0 |
   | A05 | Timeout, errore spawn, risultato assente, checks vuoti/assenti/null o di tipo errato | Mai trattati come successo |
   | A06 | Candidato/script test/input dichiarato cambiato dopo verifica; stesso argv | Vecchia ricevuta rifiutata; nessun nuovo commit/completed |
   | A07 | Config originale cambia cicli, checks o commit_paths | Contratto congelato conservato e differenza segnalata; niente override |
   | A08 | CURRENT/checkpoint incompleto, JSON ambiguo/schema ignoto/ricevuta altra run/artefatto mancante; Redis o status falsamente completed | Blocco; prosa Markdown, proiezioni Redis, exports e nomi dei file non autorizzano avanzamento |
   | A09 | M1 fallisce ma M2 corregge; ultimo ciclo fallisce | Primo caso prosegue e verifica; secondo blocca senza ciclo aggiunto |
   | A10 | Ripetuti SIGKILL prima/dopo prenotazione tentativo e fallback | Budget non si azzera e resta limitato |
   | A11 | Maker interrotto con modifica parziale | Clone preservato; nessun rilancio cieco; retry esplicito entro budget e checks successivi |
   | A12 | Due resume, alias symlink della stessa run, serve/run concorrente | Un solo proprietario; nessun doppio engine/client/check |
   | A13 | Processo superstite, PID riusato, porta di estraneo, crash nel launcher handshake | Nessun kill estraneo o avvio concorrente; blocco se incerto |
   | A14 | Crash prima/dopo oggetto commit, intento, CAS e ricevuta | Un solo commit riconosciuto; ref inatteso blocca; niente duplicati |
   | A15 | Tree/index/ref cambia nella finestra checks→commit; hook/filter mutante | Pubblicazione non autorizzata impedita, non mero controllo successivo |
   | A16 | Commit già pubblicato, crash, recheck postcommit fallisce | blocked_after_commit con OID preservato; nessun rollback/secondo commit |
   | A17 | commit_paths vuoto | completed richiede comunque checks finali |
   | A18 | Review I2: crash prima/dopo decisione, nota vuota, EOF | Review non saltata; decisione durevole applicata senza duplicazioni |
   | A19 | Run completed intatta oppure clone cambiato successivamente | Prima: nessun effetto. Seconda: divergenza segnalata, niente riuso operativo del successo |
   | A20 | Origine avanza, package aggiornato, disco pieno, fsync/rename/CAS falliscono | Nessun rebase implicito, incompatibilità esplicita, nessun avanzamento senza durabilità canonica |
   | A21 | Ricevuta finale valida nella precedente attivazione, clone/contratto immutati, crash prima commit/completed; comando controllato passa al primo avvio e fallisce al secondo | Il resume riesegue davvero i checks: nessun nuovo commit/completed, anche senza variazioni rilevabili degli input dichiarati |

   Aggiungere i casi specifici del nuovo archivio senza ridurre A01–A21:

   | ID | Scenario Redis/Markdown | Esito obbligatorio |
   | --- | --- | --- |
   | R01 | Crash prima/dopo fsync/rename di artefatti, checkpoint e CURRENT, poi prima/dopo CAS Redis | Solo CURRENT valido decide il progresso; orfani mai promossi |
   | R02 | Redis vuoto, AOF troncato o restore RDB precedente, anche con operazione locale già eseguita | Ricostruzione fedele dal canonico; nessun tentativo rimborsato, effetto duplicato o successo aggiunto |
   | R03 | Redis più avanzato o falso completed, Markdown precedente/fallito | Dispatch sospeso, nessun salto checks; riallineamento dalla fonte verificata |
   | R04 | Lease scade durante engine attivo, Redis restart, vecchio worker ritorna | Lock locale/ownership ancora richiesti; token obsoleto respinto; nessun overlap |
   | R05 | CAS Redis riuscita ma risposta persa; notifica duplicata; richiesta stessa operation ID | Stessa generazione/risultato riconosciuti, nessun nuovo tentativo |
   | R06 | CURRENT corrotto, generazioni/digest contraddittori nella catena canonica, blocchi/chiavi JSON duplicati, modifica solo prosa progress.md | Ambiguità canoniche bloccano; prosa e file orfani non cambiano la decisione |
   | R07 | Backup Markdown/clone non coerente o ripristinato indietro rispetto a Git/processi | Riconciliazione o blocco, niente rewind operativo cieco |
   | R08 | Dry-run con Redis offline e writer locale attivo | Nessuna scrittura/lease/rebuild; vista coerente oppure diagnosi di ispezione incompleta |

   Tecnica: riusare fake OpenCode e servizi del progetto, ma uccidere realmente il supervisore e avviare un nuovo processo. Barriere con pipe/handshake ai confini, non sleep arbitrari. Fault injection prima/dopo ogni scrittura durevole e side effect. Combinare unittest/subTest con sequenze a seed fissato; l'oracolo verifica invarianti e comandi realmente eseguiti, non replica il reducer.

   Regressioni: test_recovery.py, test_cycles.py, test_smoa.py, test_service_runtime.py e packaging. CI Linux e macOS per filesystem/lock/processi; prove Metal reali dedicate per cleanup e riavvio dei motori. SIGKILL non dimostra da solo resistenza a blackout: aggiungere fault injection storage e verificare la piattaforma di destinazione.

10. **Temporal self-hosted come alternativa**

   Verifica su fonti primarie; nessuno stack installato o benchmark eseguito. Temporal Server è MIT e non richiede Temporal Cloud. Release stabile osservata: v1.33.0 (17 dicembre 2026); fissare una combinazione compatibile di server, SDK, CLI e UI prima di un prototipo.

   | Aspetto | Resume nativo proposto | Temporal on-prem |
   | --- | --- | --- |
   | Persistenza del controllo | Checkpoint Markdown canonici; Redis materializza coordinamento e stato | Event History e replay del Workflow; ricevute locali per gli effetti |
   | Timer, code, attese e interventi | Limitati al supervisore locale | Meccanismi durevoli già disponibili |
   | File, Git, processi, checks | Runner e ricevute SMoA | Stesso runner e ricevute necessari |
   | Retry di azioni mutanti | Riconciliazione e budget espliciti | Activity ripetibili dopo perdita ack; idempotenza da costruire |
   | Distribuzione | Stessa macchina/clone | Worker distribuiti, ma clone e pesi non sono replicati automaticamente |
   | Gestione operativa | Redis, backup dei file canonici/clone e ricostruzione della proiezione | Server, DB, backup, monitoraggio, upgrade; UI consigliata |
   | Isolamento | Da progettare separatamente | Sandbox Workflow Python per determinismo, non isolamento OS |
   | Upgrade | Compatibilità protocollo/schema | Anche compatibilità replay e versioning Worker |

   Deployment iniziale on-prem: Temporal Server con quattro servizi interni, PostgreSQL con database temporal e temporal_visibility, UI e Worker Python sui Mac che possiedono clone e Metal. Kubernetes ed Elasticsearch non sono obbligatori. Un singolo nodo non offre HA. start-dev/SQLite del server Temporal sono per sviluppo/test; non sono l’archivio della proposta principale, che usa Redis e Markdown. Le due alternative non richiedono Redis e Temporal insieme.

   Mapping: un Workflow SmoaRun deterministico per run; Activity normali per provisioning/riconciliazione, I/P/M e verifiche intermedie. La finalizzazione deve eseguire o richiedere checks finali validi nella nuova attivazione locale: un'Activity VerifyAndFinalize può riunire ultima suite e pubblicazione, con riconciliazione idempotente. Non racchiudere tutto smoa run in una sola Activity.

   Git, filesystem, HTTP dei motori e processi restano nelle Activity. Non usare Local Activities per il solo fatto che l'inferenza è locale: sono un'ottimizzazione diversa, poco adatta a queste fasi lunghe.

   Nella variante Temporal il Workflow decide ordine, retry semantici e attese; ricevute locali durevoli attestano gli effetti e gli artefatti. Redis non è richiesto come secondo scheduler. Non mantenere due cursori autorevoli concorrenti: il piano Redis/Markdown è un’alternativa, non un altro motore da sovrapporre al Workflow. Usare operation ID stabili per distinguere una riconsegna dalla richiesta di un nuovo tentativo. Disabilitare inizialmente retry automatici ciechi dei Maker; gli exit negativi dei checks sono risultati di dominio, non errori transient da ritentare senza limite. Non moltiplicare retry Temporal e retry SMoA.

   L'activation ID identifica una nuova acquisizione locale della run dopo interruzione, non ogni replay o Workflow Task. Una riconsegna di un'operazione già finalizzata recupera la ricevuta durevole dopo averne verificato la coerenza; un'operazione incompleta acquisisce una nuova attivazione e rivalida. Questo conserva sia idempotenza sia obbligo di recheck prima di una nuova decisione finale.

   Timeout/heartbeat/cancellation non fermano automaticamente processi OS. Mantenere lock e cleanup locali; una queue per host e concurrency=1 sul singolo Worker non sono una mutua esclusione globale. Un tentativo scaduto non deve poter pubblicare dopo una nuova generazione. Se host e clone sono perduti, la storia Temporal da sola non consente il failover.

   Payload in history: identificatori, manifest e riferimenti agli artefatti interni; evitare log/diff pesanti e segreti. Backup del server non sostituisce backup del clone e delle ricevute locali.

   Un futuro prototipo Temporal deve superare la matrice comune più: perdita ack dopo Maker/commit, partizione con vecchio engine attivo, restart server/DB, restore di una history precedente agli effetti locali, Worker assente, cancellation e replay di history reali dopo upgrade. Replayer verifica la compatibilità del controllo, non la correttezza delle Activity.

   Per test temporali su Apple Silicon, il server time-skipping SDK è x64 tramite emulazione su macOS; prevedere CI x64 o test server senza time-skipping. Non è un limite equivalente della produzione.

   Adottare Temporal se diventano requisiti reali più Mac/worker, code centralizzate, approvazioni persistenti e workflow lunghi con operatori diversi. Per i cicli seriali su un solo Mac, Redis più archivio Markdown evita lo stack Temporal ma introduce comunque un servizio da gestire. La variante Temporal ridotta serve a confrontare costi di codice e operativi; non modifica questa proposta principale e non implementa Redis.

**Fonti verificabili**

- Baseline SMoA: [smoa.py](https://github.com/chirale/smoa/blob/3bf17c3d054e4d8356b0e3acbc5487f3cfacf53585c794c84c865deab2125fd7/smoa.py), [supervision.py](https://github.com/chirale/smoa/blob/3bf17c3d054e4d8356b0e3acbc5487f3cfacf53585c794c84c865deab2125fd7/supervision.py), [test recovery](https://github.com/chirale/smoa/blob/3bf17c3d054e4d8356b0e3acbc5487f3cfacf53585c794c84c865deab2125fd7/test/test_recovery.py), [test cicli](https://github.com/chirale/smoa/blob/3bf17c3d054e4d8356b0e3acbc5487f3cfacf53585c794c84c865deab2125fd7/test/test_cycles.py).
- Redis: [persistenza e limiti AOF](https://github.com/redis/docs/blob/4233ea4cfc4b81081243da27aac04a8ac6070e7b/content/operate/oss_and_stack/management/persistence.md), [lease, fencing e failure](https://github.com/redis/docs/blob/4233ea4cfc4b81081243da27aac04a8ac6070e7b/content/develop/clients/patterns/distributed-locks.md), [CAS e transazioni senza rollback](https://github.com/redis/docs/blob/4233ea4cfc4b81081243da27aac04a8ac6070e7b/content/develop/using-commands/transactions.md).
- [Temporal MIT](https://github.com/temporalio/temporal/blob/3d5633b060526deb3c357ed5158a7518b1004c45/LICENSE) e [release v1.33.0](https://github.com/temporalio/temporal/releases/tag/v1.33.0).
- [Self-hosted deployment](https://github.com/temporalio/documentation/blob/97e95f8ad64a376fe170a08a38f7f3ebab699354/docs/production-deployment/self-hosted-guide/small-deployment.mdx).
- [Activity, idempotenza e perdita ack](https://github.com/temporalio/documentation/blob/97e95f8ad64a376fe170a08a38f7f3ebab699354/docs/encyclopedia/activities/activity-definition.mdx).
- [Timeout e processi ancora attivi](https://github.com/temporalio/documentation/blob/97e95f8ad64a376fe170a08a38f7f3ebab699354/docs/encyclopedia/detecting-activity-failures.mdx).
- [SDK Python: determinismo, sandbox, test e replay](https://github.com/temporalio/sdk-python/blob/0d5b2307c06bba97aa0ddb9e1a42950ceca00062/README.md).
- [Safe deployments](https://github.com/temporalio/documentation/blob/97e95f8ad64a376fe170a08a38f7f3ebab699354/docs/develop/safe-deployments.mdx).
- [Ricerca Temporal dettagliata](/workspace/mystery-shop/resume-plan/temporal/REPORT.md).
