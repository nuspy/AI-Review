"""Configurazione per progetto: `.aigit/config.yml` (committabile, senza segreti)."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

import yaml

DEFAULTS: dict[str, Any] = {
    "analyzers": {
        # nome -> {enabled, blocking_from (opzionale: gravita' minima che blocca per QUESTO analizzatore; se manca vale gate.block_from), options...}
        # args: opzioni in piu' per lo strumento (ruff, bandit), es. ["--select", "F,B,SIM"]
        "ruff": {"enabled": True, "args": []},
        "bandit": {"enabled": True, "args": []},
        "gitleaks": {"enabled": True, "blocking_from": "medium"},
        "govet": {"enabled": True},          # Go: go vet (incluso in Go)
        "staticcheck": {"enabled": True},
        "gosec": {"enabled": True},
        "clippy": {"enabled": True, "timeout_s": 900},       # Rust: compila, la prima volta e' lento
        "dotnet": {"enabled": True, "timeout_s": 900},       # C#: dotnet build con gli analizzatori
        "eslint": {"enabled": True},                         # JS/TS: ESLint e configurazione del progetto
        "pmd": {"enabled": True, "ruleset": "rulesets/java/quickstart.xml"},
        "semgrep": {"enabled": False, "config": "p/default"},  # scarica le regole dal registro
        "orphans": {"enabled": True, "candidates": 4,        # funzioni che nessuno chiama, e chi fa gia' lo stesso lavoro
                    "history": True, "history_timeout_s": 300},   # cerca nella storia di git quando e perche' la chiamata e' sparita
        "patterns": {"enabled": True, "similarity": 0.7, "min_lines": 8,     # lo stesso lavoro scritto in piu' posti: funzioni quasi uguali,
                     "min_branches": 8, "family_methods": 3,                # lunghe catene di confronti, classi senza base comune,
                     "clump_params": 5, "clump_functions": 5},              # parametri che viaggiano sempre insieme
        "coverage": {"enabled": False, "min_total": 0, "min_changed": 0,
                     "report": ""},   # un JSON di `coverage json` gia' pronto: i test non si rieseguono
    },
    "gate": {
        "block_from": "high",          # gravita' minima che blocca, se l'analizzatore non dice altro
        "block_preexisting": False,    # problemi su righe non toccate dal diff: passabili
        "fail_on_tool_missing": False,
        "llm_mode": "advisory",        # off | advisory | blocking
        "llm_unreachable": "open",     # open = non blocca | closed = blocca
    },
    "deps": {
        "enabled": True,
        "mode": "online",              # online | cache-only | offline
        "ttl_days": 14,                # 0 = mai riverificare in automatico
        "sources": ["osv", "kev", "epss"],
        "block_from": "high",
        "block_if_kev": True,
    },
    "llm": {
        "registry_app": "aigit",       # registro llmswitch in %LOCALAPPDATA%/<app>/llm_providers.json
        "registry_path": "",           # oppure un file preciso
        "cloud_consent": False,        # il codice esce dal PC solo se lo consenti (provider cloud o CLI ad abbonamento)
        "load_models": False,          # mai caricare un modello in VRAM di iniziativa di aigit
        "lenses": ["simplicity", "security", "architecture"],
        "triage": True,
        "triage_min_severity": "medium",
        "triage_can_unblock": False,   # il triage LLM puo' togliere il blocco a un finding statico (confidenza >= 0.8)
        "judge_from": "info",       # il secondo livello di attenzione, per i finding del modello da questa gravita'
        "focus": True,                 # una domanda per ogni errore, tutta su quello: il punto, chi lo usa, la logica, lo scopo; False = quelli di un pezzo insieme, davanti al file intero
        "focus_lines": 400,            # righe mostrate attorno all'errore; il resto il modello lo chiede per nome
        "libraries_of": [],            # altri Python di cui leggere le librerie, oltre a quello del progetto (percorsi)
        "focus_rounds": 3,             # quante volte puo' chiedere altro codice
        "judge_rounds": 2,             # quante volte il giudice puo' chiedere altro codice prima di rispondere
        "judge_lines": 1500,           # righe del file mostrate al giudice: il file intero se ci sta, se no la parte attorno al pezzo
        "block_from": "high",          # gravita' minima dei finding LLM che bloccano (solo con gate.llm_mode: blocking)
        "min_confidence": 0.6,
        "max_units": 30, "max_unit_lines": 150, "max_calls": 80,
        "lenses_per_call": 0,          # criteri chiesti insieme sullo stesso codice: 0 = tutti in una domanda, 1 = uno per volta
        "packet_lines": 120,           # funzioni vicine dello stesso file riviste insieme fino a questo numero di righe; 0 = una per volta
        "workers": 1,                  # unita' in revisione insieme: utile se il server del modello serve piu' richieste alla volta
        "temperature": 0.1, "reasoning": "none", "max_tokens": 1500, "timeout_s": 180,
        "json_mode": False,            # chiede al server una risposta JSON (response_format): solo se il server lo sa fare
        "context": {                   # codice collegato mostrato al modello insieme all'unita' in revisione
            "enabled": True,
            "mode": "auto",            # auto = per coesione | depth = numero fisso di salti
            "depth": 1,                # salti, solo con mode: depth
            "max_depth": 3,            # tetto dei salti in modo auto
            "min_score": 0.45,         # coesione minima in modo auto (cala a ogni salto)
            "decay": 0.8,
            "max_items": 6, "max_lines_each": 50, "max_chars": 6000,
            "callers": True,           # chi usa questo codice (impatto di una modifica)
            "callees": True,           # cosa usa questo codice (per capirlo)
            "reach": 25,               # fin dove arriva il pezzo nel progetto: quanti punti dire al modello, una riga ciascuno (0 = nessuno)
        },
    },
    "spec": {                          # specifiche supplementari di review scritte dal team (reviews.md)
        "enabled": True,
        "path": "reviews.md",
        "max_steps": 8,                # sessioni separate in cui l'LLM divide le richieste
        "max_chars": 20000,            # oltre questo il file viene troncato
    },
    "fixes": {
        "min_severity": "low",         # il livello `fixes` della review propone una modifica per i problemi da questa gravita'
        "new_calls": True,             # le funzioni di sistema o di libreria che la correzione comincia a usare: vanno bene li' e su quei sistemi?
        "systems": [],                 # i sistemi su cui gira il programma, es. ["Windows 11", "Linux"]; vuoto = questo computer
        "blind": True,                 # chi non sa della modifica spiega le righe vecchie; se la modifica ne toglie lo scopo non passa
        "blind_lines": 16,             # righe per domanda
        "worse": True,                 # cerca che cosa peggiora per chi usa il codice: valori persi, lavoro doppio o senza fine, limiti nuovi, lucchetti lasciati, chi legge un valore cambiato
        "read_first": True,            # prima di correggere ricontrolla da sola ogni segnalazione del modello mai ricontrollata; spento = quelle restano fuori
        "redo": True,                  # dopo che una modifica e' scritta nel progetto rifa' da solo le proposte che ha superato
        "join_gap": 0,                 # righe in mezzo fino a cui due problemi si risolvono con una modifica sola (stessa funzione: sempre)
        "join_max_lines": 400,         # tetto di righe di codice di una modifica unita: oltre, resta divisa e le parti vanno in fila
        "join_max_problems": 12,
        "max_tokens": 16000, "timeout_s": 900,      # una modifica grande ha una risposta lunga
        "max_rounds": 4,               # quante volte il modello puo' chiedere altro codice prima di scrivere la modifica
        "workers": 0,                  # correzioni preparate insieme; 0 = quante domande insieme regge il modello (`llm.workers`)
        "commit": True,                # applicare una correzione fa anche il suo commit, con dentro solo i suoi file
        "commit_branch": "aigit/{date}",      # il ramo di quei commit, creato dal punto in cui si e'; vuoto = il ramo in cui si e'
        "commit_files": 20,            # una regola che tocca piu' file di cosi' si divide in un commit per cartella
        "commit_footer": "",           # righe da mettere in fondo a quei commit
        "verify": True,                # prova la correzione in una copia temporanea (sintassi, strumenti, test)
        "repairs": 2,                  # quante volte il modello rifa' da solo una correzione che non supera i controlli
        "proof": True,                 # per un errore scrive un test che fallisce prima della correzione e passa dopo
        "proof_retries": 2,            # quante volte rifa' un test che non riesce a mostrare il problema
        "page_answers": "",            # file JSON (anche .gz) con le risposte registrate del server, per le prove sulle pagine: {"GET api/x": corpo} o {"answers": {"api/x": {"status": 200, "body": ...}}}
        "impact": True,                # dopo la correzione guarda uno per uno i punti del progetto che usano cio' che cambia
        "impact_places": 60,
        "simpler_within": 8,           # una correzione fatta solo per la semplicita' non puo' aggiungere piu' righe di queste
        "most_parameters": 7,          # una correzione fatta solo per la semplicita' non puo' creare una funzione con piu' valori da passare; 0 = nessun tetto
        "related_tests": 6,            # file di test del progetto, fra quelli che riguardano i file toccati, eseguiti a ogni correzione
        "python": "",                  # il Python con cui provare i test; vuoto = l'ambiente virtuale del progetto, poi quello di aigit
        "run_tests": "auto",           # auto = i test che riguardano i file toccati, o `test_command` | never
        "test_command": "",            # un comando per tutto il progetto, es. "pytest -x -q"; vuoto = automatico
        "test_timeout_s": 300,
        "llm_recheck": True,           # per i finding da LLM: un secondo parere sul fatto che la patch li risolva
        "max_files": 20,               # file toccabili da una sola correzione
        "copy_limit_mb": 300,          # oltre questo la copia temporanea non si fa e la correzione resta «non verificata»
        "context": {"mode": "auto", "depth": 1},
    },
    "bulk": {                          # le correzioni in blocco: provate tutte insieme, con una spunta per ognuna
        "formal": True,                # quelle calcolate dagli strumenti, che le dichiarano sicure (Ruff, ESLint, Clippy)
        "proved": True,                # le proposte del modello con verifica riuscita
        "ruff_rules": "",              # regole di Ruff in piu' solo per il blocco, es. "W,F401,UP,I": quante cose sistemare
        "skip_rules": "PERF101",       # mai nel blocco, anche se lo strumento le dice sicure: PERF101 toglie la copia di una lista che puo' allungarsi durante il giro
        "tests": "related",            # related = i test che nominano i file toccati | all | never
        "tests_per_file": 3,
        "test_paths": [],              # con `all`: cosa passare a pytest; vuoto = tutto
        "pytest_args": [],             # es. ["-n", "7"] per eseguirli in parallelo (serve pytest-xdist)
        "test_timeout_s": 3600,
    },
    "tickets": {                       # sistema di ticket (Jira Cloud / Data Center): ogni azione verso di esso richiede la tua approvazione
        "enabled": False,
        "connection": "",              # nome del collegamento in %LOCALAPPDATA%/aigit/tickets.json (`aigit ticket connect`)
        "key_regex": r"\b[A-Z][A-Z0-9]+-\d+\b",
        "missing_ticket": "ignore",    # ignore | warn | block: push senza chiave di ticket nel branch o nei commit
        "conformance": False,          # il modello confronta il diff con i criteri di accettazione del ticket
        "block_unmet": False,          # un criterio non soddisfatto blocca il push (altrimenti e' solo un avviso)
        "max_diff_chars": 24000,
        "on": {                        # cosa PROPORRE dopo la review (parte solo se approvato): comment, transition, labels
            "push_passed": {"comment": False, "transition": "", "labels": []},
            "push_blocked": {"comment": False, "transition": "", "labels": []},
            "merge_to": {},            # per ramo, es. {"main": {"transition": "Done", "comment": True, "only_if_criteria_satisfied": True}}: pianificato quando il push ARRIVA su quel ramo
        },
        "finalize": {"enabled": True, "timeout_s": 300, "interval_s": 5},   # dopo un push riuscito aspetta il remote e solo allora pianifica (processo staccato)
        "create_for_deferred": {"project": "", "issue_type": "Task"},   # propone un ticket per ogni problema rinviato
    },
    "testgen": {                       # test proposti dal modello (pytest): mai nel progetto senza il tuo accetta
        "max_units": 5,                # funzioni per volta
        "timeout": 120,                # secondi per l'esecuzione di un test generato
        "tests_dir": "tests",
        "languages": ["python", "go", "javascript", "typescript", "rust", "java", "csharp", "kotlin", "c", "cpp", "php", "ruby"],   # linguaggi in cui si generano test (servono i loro strumenti per provarli)
    },
    "report": {"enabled": True, "auto_export": [], "browser": "", "dir": ".aigit/reports", "max_nodes": 30, "depth": 1, "snippet_lines": 3},
    "paths": {"exclude": [".git", ".venv", "venv", "node_modules", "target", "build", "dist", "__pycache__", ".aigit"],
              "others": []},            # file scritti da altri e tenuti com'erano (es. "lib/*_encoding.py"): si correggono solo gli errori, non si riordinano
}


def _merge(base: dict, over: dict) -> dict:
    out = deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def override(cfg: dict, pairs: list[str]) -> dict:
    """`llm.max_units=500`: cambia una voce esistente solo per questa esecuzione; ValueError se la voce non c'e' o il valore e' di un altro tipo."""
    out = deepcopy(cfg)
    for pair in pairs:
        key, sep, raw = pair.partition("=")
        *path, last = key.strip().split(".")
        node = out
        for p in path:
            node = node.get(p) if isinstance(node, dict) else None
        if not sep or not isinstance(node, dict) or last not in node:
            raise ValueError(f"voce sconosciuta: {pair!r} (esempio: llm.max_units=500)")
        value, old = yaml.safe_load(raw), node[last]
        number = isinstance(old, (int, float)) and not isinstance(old, bool)
        if isinstance(value, bool) != isinstance(old, bool) or not isinstance(value, (int, float) if number else type(old)):
            raise ValueError(f"{key}: serve un valore di tipo {type(old).__name__}, non {raw!r}")
        node[last] = value
    return out


def config_path(repo: Path) -> Path:
    return repo / ".aigit" / "config.yml"


def load(repo: Path) -> dict[str, Any]:
    p = config_path(repo)
    if p.exists():
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        return _merge(DEFAULTS, data)
    return deepcopy(DEFAULTS)


def write_default(repo: Path) -> Path:
    p = config_path(repo)
    p.parent.mkdir(parents=True, exist_ok=True)
    if not p.exists():
        p.write_text(yaml.safe_dump(DEFAULTS, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return p
