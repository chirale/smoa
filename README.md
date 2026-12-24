# SMoA 0.4 · Serial Mixture of Agents

Distribuito con [licenza MIT](LICENSE).

Un prompt, due cicli completi di Investigation, Plan e Make. OpenCode è l'unico client agentico. Python esegue il programma di lavoro anche quando nessun modello è disponibile. La macchina di riferimento è un Mac M4 Pro con 48 GB di memoria unificata.

## Installazione guidata

Su macOS o Linux, apri il terminale nella cartella estratta `smoa`. Servono Python 3.11 o successivo e Git. Per iniziare esegui

```bash
python3 smoa.py install
```

La prima domanda riguarda le fonti della ricerca.

**Come vuoi che SMoA rilevi i servizi e i modelli locali?**

| Tasto | Effetto |
| --- | --- |
| **1** o **Invio** | Rilevamento automatico degli eseguibili installati, delle impostazioni OpenCode e dei pesi presenti sul disco. La cronologia resta esclusa. |
| **2** | Stessa ricerca, con il permesso di leggere anche le cronologie zsh e bash salvate su disco per questa singola operazione. |
| **0** | Annulla prima della ricerca e dell'installazione. |

La seconda opzione aiuta se avvii un servizio con percorsi o porte personalizzati. SMoA estrae solo indicazioni utili alla configurazione. Il resoconto può includere percorsi locali, ID dei modelli e numeri di porta. Non salva righe originali o valori delle chiavi API. Le eventuali informazioni derivate rimangono nei due file locali. Il permesso di rileggere la cronologia non viene conservato.

Il rilevamento è statico. Funziona anche con tutti i motori spenti. Non interroga porte, non avvia servizi e non carica pesi. Il collaudo dei processi è un comando distinto.

Se non viene trovato un progetto Git nella directory di partenza, il programma chiede la cartella del progetto. Puoi premere Invio per indicarla più avanti, ottenendo una bozza. Puoi anche specificarla fin dall'inizio con `python3 smoa.py install --repo "$HOME/Developer/mio-progetto"`.

### File installati

| Destinazione | Contenuto |
| --- | --- |
| `~/.local/bin/smoa` | Comando che usa l'interprete Python con cui hai installato SMoA |
| `~/.local/share/smoa/0.4/` | Codice dell'applicazione e guida |
| `~/.config/smoa/mac.json` | Configurazione usata da probe e run |
| `~/.config/smoa/mac.discovery.json` | Risultato dell'inventario e voci eventualmente mancanti |

L'installazione riguarda solo il tuo utente e lascia invariati i file di configurazione della shell. Se il profilo esiste già, lo conserva e non ripete la ricerca. Un altro eseguibile chiamato `smoa` nella destinazione blocca l'installazione senza venir sostituito.

Con una configurazione completa, puoi usare il comando installato anche da un'altra cartella. Se `~/.local/bin` è nel PATH puoi usare direttamente `smoa`.

```bash
~/.local/bin/smoa probe
~/.local/bin/smoa run --prompt-file richiesta.md
```

Per ripetere la ricerca senza modificare il profilo esistente puoi eseguire `~/.local/bin/smoa discover --repo "$HOME/Developer/mio-progetto" --out mac-2.json`. Usa poi `~/.local/bin/smoa probe mac-2.json` e `~/.local/bin/smoa run mac-2.json --prompt-file richiesta.md`. Ogni nuova ricerca interattiva ripropone la scelta. Le esecuzioni ordinarie dei due cicli non la richiedono.

### Uso non interattivo

Senza terminale la cronologia è esclusa per impostazione predefinita. Il programma ignora eventuali risposte inviate tramite pipe al menu. I comandi `install` e `discover` supportano tre opzioni alternative.

- `--no-history` salta la domanda e usa soltanto il rilevamento automatico.
- `--with-history` autorizza esplicitamente le cronologie standard per una sola esecuzione.
- `--history PERCORSO` autorizza soltanto il file indicato. L'opzione è ripetibile.

Per rimuovere questa versione puoi eliminare il comando e la cartella del codice indicati nella tabella. I profili nella cartella di configurazione sono indipendenti e si possono conservare.

## Generare mac.json senza installare

Dalla cartella estratta `smoa`, indica il progetto locale su cui intendi lavorare. Tieni i file di configurazione fuori dal repository, perché possono contenere percorsi dell'account e nomi di modelli.

```bash
python3 smoa.py discover --repo "$HOME/Developer/mio-progetto"
```

Sostituisci il percorso con quello reale. Se usi un ambiente virtuale o un gestore di versioni, esegui il comando nel terminale in cui normalmente trovi gli eseguibili. Con `--inventory-only` puoi vedere il resoconto sul terminale senza creare file.

La discovery è locale e non avvia né OpenCode né i motori di inferenza. Non esegue le righe della history. Ricostruisce i comandi da argomenti ammessi, con ascolto su 127.0.0.1. Usa la libreria standard di Python e non invia prompt.

| Fonte | Cosa si può ricavare | Limite |
| --- | --- | --- |
| History zsh e bash salvata su disco, solo con consenso | Avvii riconosciuti, porte, directory dei pesi, percorsi locali e contesto di DwarfStar | Un comando può essere vecchio o non avere mai funzionato. |
| File e impostazioni dei motori | Posizione e dimensione dei GGUF, directory safetensors, indici e parti mancanti | Una verifica strutturale non prova compatibilità o caricabilità in 48 GB. |
| OpenCode locale JSON o JSONC | Provider, porta, alias e ID del server | Un provider dichiarato non implica che il modello sia residente. |
| PATH, directory standard e percorsi espliciti | Eseguibili da inserire nei comandi di avvio | Un percorso trovato solo nella history resta un suggerimento. |
| Repository | Radice Git ed eventuale comando pytest suggerito | Se il progetto usa altri test, specificare `--check`. |

### I due file generati

- **mac.json** segue lo schema dei due cicli IPM. I cinque profili sono riutilizzati nelle sei sessioni. La sequenza proposta continua a partire da U_MG15, D_M5N e X_I2M, poi passa a X_G4, U_MG15 e U_QCN. Il campo `commit_paths` resta vuoto.
- **mac.discovery.json** contiene l'inventario complessivo, incluse le varianti non assegnate, il percorso dei pesi, il formato, i byte, i controlli strutturali, le corrispondenze con OpenCode, le variabili d'ambiente richieste e i problemi di ogni profilo. I campi `matches_by_service` e `routes_seen_in_history` aiutano a distinguere configurazioni dichiarate e comandi osservati.

I due file sono creati con permessi privati. Il programma rifiuta di sovrascriverli. Per una nuova esecuzione usa ad esempio `--out mac-2.json`. La configurazione è una **bozza** se ci sono voci da chiarire. Il campo `configured` del resoconto indica se gli abbinamenti e le impostazioni del progetto sono completi. Le variabili necessarie ma assenti sono in `env_missing`. La prova del caricamento effettivo è separata.

### Come risolvere le ambiguità

Usa solo le opzioni che servono. Questo esempio include un disco esterno, un eseguibile compilato a mano e una variante specifica del modello.

```bash
python3 smoa.py discover --repo "$HOME/Developer/mio-progetto" \
  --models "/Volumes/Modelli/LLM" \
  --bin "dwarfstar=$HOME/Developer/ds4/ds4-server" \
  --select "X_G4=/Volumes/Modelli/LLM/Gemma-4-4bit" \
  --route "X_G4=omlx/Gemma-4-4bit" \
  --check "python3 -m pytest -q" \
  --out mac-2.json
```

- `--select` sceglie la directory di un modello safetensors oppure il file GGUF, per un gruppo suddiviso la prima parte. `--route` sceglie una voce OpenCode locale esistente. Se i nomi del modello su disco e nel provider non coincidono, usa entrambe le opzioni. Ripetile per cambiare altri profili.
- `--models` aggiunge una cartella mirata. Evita la home intera e la radice del volume. La ricerca automatica include cartelle di oMLX, Hugging Face, Unsloth Studio, LM Studio, `~/Models`, le directory dedotte dagli avvii e, quando identificabili, i pesi di DwarfStar. Ignora modelli incompleti per l'assegnazione. Le voci dubbie restano visibili nel resoconto.
- `--bin` ammette i nomi `unsloth`, `omlx`, `dwarfstar` e `opencode`. Se un eseguibile appare soltanto come percorso assoluto nella cronologia, controlla `binary_hints`. I percorsi relativi richiedono un riferimento esplicito, ad esempio un comando `cd … && ./ds4-server …` nella stessa riga.
- `--history` sostituisce le history predefinite, incluse quelle delle sessioni macOS, con uno o più file regolari. `--no-history` salta questa fonte. Le righe di sessioni ancora aperte potrebbero non essere state scritte su disco. Gli alias di shell, gli script complessi e le sostituzioni di comandi non vengono interpretati.
- `--opencode-config` permette di indicare file alternativi. Si riconoscono le forme statiche V1 e V2. Per l'avvio diretto si considerano endpoint HTTP espliciti su localhost o 127.0.0.1 con porta e percorso base vuoto o `/v1`. I provider remoti, dinamici o con credenziali nell'URL vengono esclusi. La porta corrente di OpenCode prevale su un vecchio avvio. Il servizio non viene riconfigurato durante la discovery.
- Il programma non estrae le chiavi API dalla cronologia. Usa i nomi delle variabili previsti nel profilo di esempio. Non allegare la tua history alla chat. Prima di condividere il resoconto valuta se oscurare i percorsi personali.

Se il modello ha più quantizzazioni, il programma cerca prima una corrispondenza esatta con l'ID del server. Se due varianti restano equivalenti si ferma all'elenco delle candidate. In caso di singola corrispondenza di famiglia segnala `famiglia` nel resoconto. Non stima la qualità di un modello dalla frequenza di utilizzo.

Quando la configurazione è completa, si può collaudare un servizio alla volta con `python3 smoa.py probe mac.json` e usare `python3 smoa.py run mac.json --prompt-file richiesta.md`. Il collaudo carica i pesi e arresta i servizi. A differenza della discovery richiede le installazioni reali.

## Prova immediata

Dalla cartella estratta `smoa`, con Python 3.11 o successivo e Git su macOS o Linux, la demo non richiede altri pacchetti.

```bash
python3 smoa.py demo --out prova-ipm
python3 -B -m unittest -v
```

La demo usa un esempio fisso e servizi HTTP locali simulati. I processi, la sequenza di arresti e avvii, i file, le verifiche e il commit nel clone sono reali. Nell'esempio due esportatori perdono il valore zero. Dopo il primo intervento passano cinque prove su sei. La seconda indagine trova il caso CSV residuo e il secondo intervento porta il totale a sei su sei. La cartella `esempio` contiene le consegne di una prova già eseguita.

Con i propri modelli si configura la macchina una volta. Per ogni lavoro basta poi il seguente comando dalla cartella del programma.

```bash
python3 smoa.py run mac.json --prompt-file richiesta.md
```

In alternativa si può scrivere il prompt nella shell con `--prompt "Correggi la perdita degli eventi di durata zero"` o passarne uno multilinea da standard input con `--prompt-file -`. In un terminale, senza opzioni né campo `brief` nella configurazione, il programma chiede la richiesta iniziale una sola volta. I prompt espliciti hanno precedenza sul vecchio campo `brief`. Ogni esecuzione stampa la propria directory. Si può scegliere una directory nuova ed esterna al progetto con `--out`.

## La parabola del metodo

![Percorso dal III al II, poi al I e al IV quadrante](quadranti.svg)

L'asse orizzontale va dal descrittivo al prescrittivo. L'asse verticale va dall'analitico al sintetico. Le tre sessioni di ciascun ciclo attraversano quattro quadranti perché il II appartiene sia alla conclusione di Investigation sia all'inizio di Plan.

| Passaggio | Operazione | Consegna |
| --- | --- | --- |
| III → II · Investigator | Scompone la richiesta in domande. Formula tesi e antitesi, cerca riscontri e controesempi, ricostruisce punti fermi e questioni aperte. Lascia la decisione progettuale al Planner. | `investigation.md` |
| II → I · Planner | Rilegge le prove nel repository, distingue i vincoli dalle ipotesi e formula la sintesi progettuale. La revisione critica e la decisione restano nella stessa sessione Plan. | `plan.md` |
| I → IV · Maker | Apre una sessione Build nuova. Scompone la decisione in azioni, modifica il codice e registra ciò che ha fatto. | `maker.md`, diff e verifiche |

Nel III si scompongono domande. Nel IV si scompongono azioni. La distinzione impedisce che una lista di possibili soluzioni diventi il piano prima che il problema sia stato verificato.

La tesi e l'antitesi sono due posizioni motivate nello stesso documento. Il codice controlla che il documento esponga le sezioni attese e che contengano testo. Il giudizio sulla forza delle prove resta al Planner. Se manca un titolo richiesto o una sezione è vuota, il risultato parziale viene conservato in un file `*.incomplete.md` e la sequenza si arresta.

### Sei sessioni OpenCode

Questa distribuzione riprende le due righe dei riquadri dello schizzo iniziale. È modificabile in `sequence`. I nomi brevi rappresentano profili configurabili, senza presupporre quali varianti siano installate.

| Fase | Agente OpenCode | Profilo proposto | Al prompt originale si aggiunge |
| --- | --- | --- | --- |
| I1 | plan | Unsloth Studio · U_MG15 | Il mandato di indagine |
| P1 | plan | DwarfStar · D_M5N | L'indagine I1 |
| M1 | build | oMLX · X_I2M | Il piano P1 |
| I2 | plan | oMLX · X_G4 | Diff di M1, file nuovi ed esiti dei test |
| P2 | plan | Unsloth Studio · U_MG15 | L'indagine I2 |
| M2 | build | Unsloth Studio · U_QCN | Il piano P2 |

**I2 è la review.** La prima soluzione diventa un'ipotesi da mettere alla prova. I2 può leggere il repository aggiornato. Vede direttamente le differenze e gli esiti, senza ereditare la discussione che ha prodotto il primo piano. Se tutto funziona, P2 può prescrivere la sola convalida e M2 può chiudere senza cambiare una riga. Anche in questo caso il secondo ciclo si conclude.

Per impostazione predefinita entrambi i passaggi da Investigation a Plan sono delegati. Se si desidera intervenire esclusivamente dopo I2, aggiungere `--review-second` in un terminale. A servizio spento, si può scrivere una precisazione o premere Invio per delegare. Solo P2 e M2 ricevono l'eventuale nota.

### Cosa accade quando non è caricato alcun modello

La sequenza `I1 → P1 → M1 → I2 → P2 → M2` è definita in Python. Gli agenti non selezionano la fase successiva e non ricevono il compito di sostituire il servizio che li sta eseguendo.

1. Il supervisore ottiene un lock per utente per l'intera esecuzione. Prima di ogni avvio verifica le porte configurate. Se una è occupata, si ferma senza terminare processi estranei.
2. Avvia il servizio in primo piano in un gruppo di processi dedicato. Carica i pesi con il meccanismo specifico del motore e verifica lo stato disponibile. Se il caricamento fallisce o l'identità resta ambigua, interrompe il passaggio.
3. Avvia una nuova sessione OpenCode con agente e modello espliciti. Registra la consegna nella cartella del ciclo.
4. Chiude il gruppo del servizio e attende che sia scomparso. Ricontrolla le porte prima di procedere. Se necessario, dopo la scadenza, può forzare l'arresto del solo gruppo che ha avviato.
5. Con il servizio spento, dopo ciascun Maker, calcola il diff ed esegue i comandi di test. Le verifiche fallite dopo M1 alimentano I2. Dopo M2 determinano un esito negativo, senza commit automatico né terzo ciclo.

Il profilo iniziale comporta sei avvii e sei spegnimenti. Per semplicità il supervisore riavvia anche oMLX tra M1 e I2 e Unsloth tra P2 e M2. Questo sacrifica il riuso della memoria del processo e della cache fra quei passaggi. I tempi di avvio e arresto sono misurabili nel registro.

### Contenimento del consumo di token

Il supervisore usa solo API di gestione. Non invia un prompt di riscaldamento. Non esiste un agente addizionale che controlla gli altri. I ruoli ricevono il prompt originale e la consegna immediatamente pertinente. Il materiale grezzo di M1 è inviato soltanto a I2, con un limite di 7000 caratteri per ciascuno dei tre allegati. I file completi rimangono nella directory della prova. Per diff molto lunghi I2 può ispezionare il clone.

Sei sessioni possono generare più di sei richieste di inferenza. OpenCode può richiamare strumenti e svolgere attività ausiliarie. Prima di eseguire il progetto reale, controllare provider, modelli per titoli e riassunti, permessi dei sottoagenti e opzioni di preriscaldamento. Il campo `prompt_chars` è un conteggio di caratteri delle istruzioni iniziali, non una misura dei token totali. Non sono stati misurati risparmi sui modelli reali.

## Configurazione dell'M4 Pro

Usare il file generato da `discover`. Per una configurazione manuale si può anche copiare `mac.example.json` in `mac.json`. Risolvere gli eventuali valori `CHANGE_…` prima dell'avvio. Il comando di avvio di ogni profilo è una lista di argomenti eseguita senza shell. Usare percorsi assoluti o programmi nel PATH. Il supervisore non esegue righe prelevate dalla history.

- `repository` è un repository Git locale. Viene clonato lo stato committato in `repo/` e rimosso il remote origin. I file ignorati, le modifiche locali non committate e gli ambienti virtuali non vengono trasferiti.
- `checks` elenca i comandi deterministici da eseguire nel clone. Le dipendenze devono essere accessibili. Il comando pytest è un esempio sostituibile.
- `commit_paths` vuoto lascia le modifiche nel clone per l'ispezione. Indicando singoli percorsi relativi si abilita un commit locale dopo le verifiche positive e il controllo del perimetro. Nella demo è abilitato per `mapper.py`. Il programma non esegue push.
- `model` è l'ID esposto dal servizio. `opencode_model` è la chiave `provider/modello` già configurata in OpenCode. Entrambi devono puntare agli stessi pesi nello stesso servizio locale. `key_env` indica il nome della variabile di ambiente contenente la chiave del server. I provider OpenCode vanno configurati separatamente una sola volta.
- I comandi contengono le porte di esempio 8888, 8000 e 8100. Se cambiano, aggiornare sia `port` sia il corrispondente argomento del comando e l'URL del provider OpenCode.

| Motore | Accensione e caricamento | Controllo |
| --- | --- | --- |
| Unsloth Studio | CLI locale e richiesta di gestione a `/api/inference/load` con percorso assoluto `studio_model_path` dei pesi già disponibili | `/api/health`, percorso univoco da `/api/inference/status` e ID in catalogo. Serve una chiave con accesso alla gestione. |
| oMLX | `omlx serve --headless` e caricamento esplicito tramite `/v1/models/{id}/load` se necessario | `/v1/models/status` deve mostrare il solo ID richiesto residente e nessun altro modello in caricamento. |
| DwarfStar | `ds4-server -m` con GGUF esplicito nella propria directory di lavoro | Processo attivo e ID disponibile in `/v1/models`. Il file scelto all'avvio resta la fonte dell'identità dei pesi. |

Le opzioni di avvio, le risposte degli endpoint e i permessi delle chiavi possono variare con la versione. In particolare il controllo di Studio richiede un percorso verificabile. Su versioni che riportano solo un nome breve il prototipo si ferma. Verificare che non ci siano servizi avviati al login, modelli precaricati o altri client che agiscono sugli stessi motori. Il supervisore controlla i propri gruppi di processi e gli endpoint configurati. Non misura direttamente i byte di memoria unificata rilasciati né può governare processi esterni indipendenti.

Con 48 GB, la variante dei pesi e la lunghezza di contesto sono importanti quanto il nome del modello. Per un primo collaudo di Mistral 5 Nano ho previsto DwarfStar con un file scelto localmente e contesto di 8192 token. È un valore di prova. Registrare pressione di memoria e swap prima di aumentarlo.

### Collaudo dei motori senza inferenza

```bash
python3 smoa.py probe mac.json --out verifica-motori
```

`probe` percorre le stesse sei configurazioni e chiude ogni servizio senza invocare OpenCode, generare testo o modificare un repository. È facoltativo. Con `run` il caricamento avviene comunque a ogni fase. Il risultato positivo di `probe` verifica il controllo dei servizi. Il comportamento di OpenCode va poi collaudato con un task reale.

## Come leggere un'esecuzione

`request.md` conserva la richiesta iniziale. `cycle-1/` e `cycle-2/` contengono le tre consegne di ciascun ciclo. `events.jsonl` registra le fasi, i profili, i tempi e gli esiti. `M1.checks` e `M2.checks` riportano le singole prove. Il campo `failed` del registro conta i comandi falliti. `M1.diff` e `M2.diff` sono cumulativi rispetto alla revisione iniziale. I file nuovi non ancora tracciati sono elencati nei corrispondenti file `.untracked`.

Usare configurazioni e repository attendibili. Il clone separa i file del lavoro e non isola i processi dal sistema operativo. Limitare i permessi di OpenCode al progetto, evitare provider remoti e segreti nei prompt, che sono passati al client come argomenti di processo. Dopo un'interruzione il programma lascia disponibili log e stato del clone. La ripresa automatica dopo un arresto imprevisto non è implementata.

**Stato del prototipo.** Menu e installazione provati in un terminale simulato su Linux. Testato offline con directory utente, cronologie e file di pesi sintetici, compresa un'esecuzione completa dei due cicli con CLI e servizi simulati usando il file generato senza modifiche. I motori reali, i profili installati e il rilascio effettivo della memoria sull'M4 Pro devono ancora essere collaudati.

## Riferimenti per verificare le versioni

- [zsh e formati della history](https://zsh.sourceforge.io/Doc/Release/Options.html) e [cache di Hugging Face](https://huggingface.co/docs/huggingface_hub/guides/manage-cache).
- [OpenCode CLI](https://opencode.ai/docs/cli/), [agenti](https://opencode.ai/docs/agents/), [provider](https://opencode.ai/docs/providers/) e [configurazione](https://opencode.ai/docs/config/).
- [Unsloth Studio e CLI](https://github.com/unslothai/unsloth/blob/main/README.md) e [gestione dell'inferenza nella CLI](https://github.com/unslothai/unsloth/blob/main/unsloth_cli/_inference.py).
- [oMLX CLI](https://github.com/jundot/omlx/blob/main/README.md), [API di gestione](https://github.com/jundot/omlx/blob/main/docs/admin-api.md) e [stato dei modelli](https://github.com/jundot/omlx/blob/main/omlx/server.py).
- [DwarfStar server](https://github.com/antirez/ds4/blob/main/docs/SERVER.md) e [modelli supportati](https://github.com/antirez/ds4/blob/main/docs/MODELS.md).
