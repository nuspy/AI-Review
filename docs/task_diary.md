# Diario dei task — aigit-review

Aggiornato il 13/12/2026.

## In corso adesso
- Niente di avviato: la GUI è completa tranne i grafici; i commit sono solo locali (si aspetta l'ok dell'utente per il push). Prossimo passo da decidere: lenti mancanti e prova con un modello vero, oppure i ticket (fase 5).

## In coda (senza GPU)
- Piccole rifiniture della fase 1: togliere i doppioni tra advisory dello stesso problema (GHSA e PYSEC), aggiungere Semgrep, copertura dei test e fonte Exploit-DB.
- Diagrammi del documento: oggi solo per Python, JS/TS e Java (grafo dei file) e classi Python; tutti gli altri linguaggi con tree-sitter nella fase 3.
- Resto della GUI: grafici (mappa per cartella, grafo delle dipendenze, gravità per categoria), scheda dei test generati, modifica del testo di una lente, aggiunta di un provider dalla pagina.
- Fase 5b: pre-studio dei ticket (scarico, collegamento al codice, analisi preliminare, implementazione proposta, bozze di commento ed email con approvazione).
- Giudizio dell'LLM sui criteri di lente da affinare dopo la prima prova con un modello vero (soglie di confidenza, lunghezza dei prompt).
- Fase 4: GUI web in React.
- Fase 5: integrazione ticket (Jira per primo) con verifica dei criteri e azioni dopo il push.
- Fase 6, parte rimasta: diagrammi di classi per gli altri linguaggi, prova di staticcheck/gosec/PMD con gli strumenti veri.
- Fase 7: generazione dei test.
- Fase 8: skill per agente e pacchettizzazione.

## In coda (con GPU)
- Prova con un modello locale vero via llmswitch (LM Studio).

## Decisioni in attesa dell'utente
- Quale licenza mettere sul repository pubblico AI-Review (ora non ce n'è nessuna).
- Come mappare gli stati dei ticket (si scopre dal workflow del Jira collegato, quando si arriva alla fase ticket).

## Fatti
- 13/12/2026: copertura dei test per Python (fase 6). Esegue pytest sotto coverage e controlla due soglie: totale e righe toccate dal push (min_total, min_changed; 0 = non controllare); elenca per file le righe nuove non coperte; un test che fallisce è un finding a sé (alta gravità); il file .coverage resta in una cartella temporanea. Spenta di default perché esegue i test. Provata per davvero con pytest e coverage su un progetto di prova.
- 13/12/2026: lenti di revisione mancanti (fase 6). Aggiunte sette lenti predefinite: pattern (catalogo con «come si riconosce» e «come si trasforma» e diagrammi prima/dopo), deployment e operabilità, uso delle librerie, qualità dei test, prestazioni e concorrenza, correttezza e gestione errori, API e compatibilità. In tutto dieci lenti; accese di default restano le tre di prima (si accendono dalle Impostazioni); blocca solo la sicurezza. Un test ha trovato due lenti che non chiedevano il suggerimento di correzione (errors, architecture): corrette. Il testo delle lenti NON è tarato su un modello vero.
- 13/12/2026: analizzatori per gli altri linguaggi (fase 6, prima parte). Go (go vet, staticcheck, gosec), Rust (cargo clippy), C# (dotnet build con gli analizzatori .NET), JS/TS (l'ESLint del progetto, senza scaricare nulla), Java (PMD), Semgrep (spento di default). Lavorano per progetto (go.mod, Cargo.toml, .csproj, package.json) e tengono solo i file del push; strumenti cercati nel PATH, nelle cartelle di Go e Cargo o in analyzers.NOME.path; se manca configurazione o strumento il motivo è detto e l'analizzatore si salta. Provati per davvero go vet, clippy, dotnet ed ESLint (parser su uscite vere registrate in tests/fixtures + esecuzione reale) e un git push vero su un repository con Python, Go, Rust, C# e JS: bloccato da eslint:no-eval. NON provati con lo strumento vero: staticcheck, gosec, PMD, Semgrep (formato da documentazione, provati su uscite d'esempio). Non coperti: SpotBugs, Checkstyle, strumenti che richiedono una build Maven/Gradle.
- 13/12/2026: resto della GUI (fase 4). Nuova review dalla GUI (staging, commit, da un commit a oggi, cartella o modulo, tutto il progetto; anteprima di file e righe; esecuzione in background con la fase in corso, una alla volta), impostazioni (cosa blocca, controllo del modello, codice collegato, librerie, correzioni, lenti, analizzatori, provider per ruolo, hook pre-push e pre-commit; ogni valore è validato e scritto in config.yml, niente comandi né percorsi), scheda Librerie (stato salvato senza rete, ricontrollo per una o per tutte, versioni multiple, KEV, versione che risolve), accordion del codice collegato a profondità regolabile, esporta (HTML, Markdown, PDF, SARIF, JSON, zip), confronto tra review, filtri con maiuscole, parola intera e regex, barra di navigazione in basso su telefono. Provato nell'app vera con Chrome: 41 + 63 controlli (chiamate al backend, file su disco, hook creati e tolti, SARIF scaricato, OSV reale per requests 2.19.0, nessuno scorrimento orizzontale a 360 e 390 px, bersagli da 44 px, nessun errore in console). Trovati e corretti: un provider locale indicato come cloud, un'etichetta sbagliata nel menu dei test, campi numerici sotto i 44 px. NON fatto: grafici (mappa per cartella, grafo), scheda test, modifica del testo di una lente, aggiunta di un provider dalla pagina.
- 13/12/2026: prima fetta della GUI (richiesta dell'utente: diff in stile GitHub, modifica inline con salvataggio, screenshot). Correzioni mostrate come diff GitHub (righe verdi e rosse leggere, numeri di riga, + e -, intestazioni @@, parole cambiate evidenziate) nella GUI, nel documento di review (blocco diff in Markdown e tabella nell'HTML esportato). Modifica inline di ogni file della correzione: si salva senza toccare il progetto, la verifica diventa «da rifare» e si rilancia dal bottone; si può sostituire un solo file o tutto, sempre con doppia conferma; comandi equivalenti `aigit fix apply --file`, `aigit gui`, `aigit spec open` (apre la GUI sulla pagina Regole). Pagine: Problemi (filtro E/O/NON, grigi, gravità a parole), Problema (codice, falso positivo, genera correzione), Correzione, Regole (reviews.md e sessioni, bottone «Rifai le sessioni»). Provata nell'app vera con Chrome: 41 controlli su chiamate al backend, file su disco, nessun commit, nessuno scorrimento orizzontale a 360 e 390 px, bersagli da 44 px, nessun errore in console. Screenshot in docs/screenshots. Server solo su 127.0.0.1 con token e controllo dell'host. Trovato e corretto un difetto: dopo aver applicato un file la correzione non si ricostruiva più.
- 13/12/2026: README scritto, progetto pubblicato su https://github.com/nuspy/AI-Review (commit iniziale sul ramo main) e aggiunto al profilo https://github.com/nuspy/ in seconda posizione, dopo TaDaMoo, con scheda e descrizione. Nessuna licenza scelta: da decidere.
- 13/12/2026: fase 3 finita. Grafo del codice con tree-sitter (Python, Java, JS/TS, Rust, C#, Go): simboli, import e riferimenti pesati per vicinanza; un nome ambiguo non viene indovinato. Il contesto collegato (chi usa il codice e cosa usa) arriva al modello a profondità per coesione o a numero fisso di salti. Correzioni su più file (`aigit fix propose|show|apply|discard|list`): il modello propone modifiche «cerca e sostituisci», si provano in una copia temporanea (sintassi, analizzatori, test) e si scrivono nel progetto solo con `apply`, senza mai committare. Verificato con test su progetto Python reale con pytest, fine riga CRLF conservata, file cambiato dopo la proposta rifiutato. Import per Rust, C# e Go anche nei diagrammi del report.
- 13/12/2026: fase 3b finita. `reviews.md` per ogni progetto con le regole supplementari del team; l'LLM le divide in sessioni separate (una chiamata propria per tema, con solo le sue istruzioni) e rifà la divisione quando il file cambia o a richiesta (`aigit plan refresh`); senza modello si divide per titoli; richieste non verificabili leggendo il codice elencate a parte. Comandi `aigit spec init|show|open|path` e `aigit plan show|refresh`. Il bottone nella GUI e la scheda di modifica arrivano con la GUI (fase 4). 90 test automatici passano.
- 13/12/2026: piano approvato (file di piano nella cartella utente di Claude).
- 13/12/2026: creata la cartella del progetto, il repository git e l'ambiente Python con Ruff e Bandit.
- 13/12/2026: fase 0 e 1 finite e verificate. Hook pre-push vero in un repo di prova con remote locale: il push con codice difettoso e una libreria vulnerabile viene bloccato; dopo aver segnato falsi positivi e un rischio accettato il push passa. Hook pre-commit solo su richiesta. Export SARIF funzionante. Gitleaks non è installato su questo PC (lo strumento viene saltato con un avviso).
- 13/12/2026: fase 1b finita e verificata. Lo stato delle librerie si salva e non si rifà finché è valido; ricontrollo a richiesta (`aigit deps --recheck`); versioni diverse della stessa libreria sono voci separate; dati reali da OSV, più KEV ed EPSS. Parser per Python, npm, Cargo, Maven, NuGet e Go.
- 13/12/2026: 14 test automatici passano (senza rete, OSV simulato).
- 13/12/2026: ogni review scrive un documento Markdown con cosa è stato fatto, trovato, cambiato e NON cambiato, più diagrammi Mermaid (architettura e dipendenze, classi, librerie, flusso della review, vicinato di ogni problema bloccante). I diagrammi sono stati disegnati davvero con Mermaid locale in Chrome senza interfaccia: 6 su 6 si renderizzano e un diagramma rotto di prova viene riconosciuto. Gli advisory doppi (GHSA e PYSEC) ora sono fusi.
- 13/12/2026: fase 2 finita. Collegamento ai modelli tramite llmswitch (un provider per ruolo: triage, review, judge, fix, study), cache delle risposte, registro delle chiamate, consenso esplicito per il cloud (anche i CLI ad abbonamento contano come cloud), mai caricamento di modelli in VRAM da parte di aigit. Triage dei risultati statici, tre lenti (semplicità, sicurezza, architettura), giudice di conferma, segreti rimossi dai prompt, file sensibili mai inviati, righe inventate dal modello scartate. In modalità consiglio i finding LLM non bloccano mai; in modalità blocco solo con confidenza e gravità sufficienti. Comandi `aigit llm status|add|use|test|lenses`. Provato con un server HTTP finto, registro vero e hook vero; 47 test automatici passano. NON ancora provato con un modello vero (LM Studio e vLLM erano spenti).
- 13/12/2026: export `aigit export` in md, md-img (diagrammi come immagini SVG), html (file unico), pdf, sarif, json e bundle zip. Verificato a vista l'HTML su desktop e a 390 px (nessuno scorrimento orizzontale). 26 test automatici passano.

## Decisioni già prese
- Motore in Python, GUI web locale in React con API FastAPI.
- Modelli LLM collegati tramite la libreria dell'utente `C:\Projects\llmswitch` (niente LiteLLM).
- Hook `pre-push` più comandi `aigit push/commit/review`.
- Le librerie già verificate non si riverificano finché lo stato è valido; ricontrollo sempre possibile a mano.
- Ogni azione sui ticket richiede sempre l'approvazione di una persona, anche i cambi di stato. Nessuna modalità automatica.
- L'hook pre-commit è facoltativo: si attiva solo dalla GUI o con un comando esplicito.
- Soglie uguali per tutti i branch.
- Jira: supportare sia Cloud sia Data Center, con OAuth o token personale a seconda della configurazione.
- Tutto resta in locale (GUI e dati sul PC).
- Alla prima esecuzione i problemi già presenti diventano "debito" e bloccano solo i nuovi (baseline).

## Altri progetti aperti
- Nessuno collegato a questo.
