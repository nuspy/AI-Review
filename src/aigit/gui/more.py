"""Altre API della GUI: nuova review in background, impostazioni, librerie, codice collegato, export, confronto.

Tutto passa dal token e dal controllo dell'host di `server.create_app`; qui si aggiungono solo le rotte.
"""
from __future__ import annotations

import re
import time
from pathlib import Path

import yaml
from fastapi import Body, Depends, FastAPI
from fastapi.responses import FileResponse

from .. import config as cfgmod
from .. import context as ctxmod
from .. import gitutil, hooks, reach, scope as scopemod
from ..graph import CodeGraph
from ..llm import LlmGateway
from ..llm.gateway import ROLES
from ..llm.lenses import load_lenses
from ..llm.units import build_units
from ..models import Severity
from ..report import export as exp
from ..store import Store

SEV = ["info", "low", "medium", "high", "critical"]
_REF = re.compile(r"^[\w./^~@{}-]+(\.\.\.?[\w./^~@{}-]+)?$")

# chiave puntata -> regola. Solo cio' che e' qui si puo' cambiare dalla GUI (niente comandi da eseguire, niente percorsi).
SETTINGS: dict[str, dict] = {
    "gate.block_from": {"enum": SEV, "label": "Gravità minima che blocca il push"},
    "gate.block_preexisting": {"type": "bool", "label": "Blocca anche i problemi già presenti (su righe non toccate)"},
    "gate.llm_mode": {"enum": ["off", "advisory", "blocking"], "label": "Controllo del modello: spento · solo consigli · può bloccare"},
    "gate.llm_unreachable": {"enum": ["open", "closed"], "label": "Se il modello non risponde: non bloccare · bloccare"},
    "gate.fail_on_tool_missing": {"type": "bool", "label": "Blocca se manca uno strumento di analisi"},
    "deps.enabled": {"type": "bool", "label": "Controlla le librerie"},
    "deps.mode": {"enum": ["online", "cache-only", "offline"], "label": "Librerie: rete · solo stato salvato · offline"},
    "deps.ttl_days": {"type": "int", "min": 0, "max": 365, "label": "Giorni di validità di una verifica (0 = mai riverificare da sola)"},
    "deps.block_from": {"enum": SEV, "label": "Librerie: gravità minima che blocca"},
    "deps.block_if_kev": {"type": "bool", "label": "Blocca se la vulnerabilità è sfruttata attivamente (CISA KEV)"},
    "llm.triage": {"type": "bool", "label": "Il modello giudica i risultati degli strumenti"},
    "llm.triage_min_severity": {"enum": SEV, "label": "Triage da questa gravità"},
    "llm.triage_can_unblock": {"type": "bool", "label": "Il triage può togliere il blocco a un problema statico"},
    "llm.judge_from": {"enum": SEV, "label": "Seconda lettura, che scarta i falsi allarmi: da questa gravità"},
    "llm.focus": {"type": "bool", "label": "Verifica ogni errore da solo: il punto, chi lo usa, la logica, a cosa serve"},
    "llm.judge_lines": {"type": "int", "min": 200, "max": 20000, "label": "Righe del file mostrate alla seconda passata"},
    "llm.block_from": {"enum": SEV, "label": "Finding del modello: gravità minima che blocca"},
    "llm.min_confidence": {"type": "float", "min": 0, "max": 1, "label": "Confidenza minima per bloccare"},
    "llm.max_calls": {"type": "int", "min": 1, "max": 100000, "label": "Chiamate al modello al massimo per review"},
    "llm.max_units": {"type": "int", "min": 1, "max": 100000, "label": "Funzioni/classi rivedute al massimo per review"},
    "llm.cloud_consent": {"type": "bool", "label": "Consenso a mandare il codice a modelli nel cloud"},
    "llm.context.enabled": {"type": "bool", "label": "Mostra al modello il codice collegato"},
    "llm.context.mode": {"enum": ["auto", "depth"], "label": "Codice collegato: per coesione · numero fisso di salti"},
    "llm.context.depth": {"type": "int", "min": 0, "max": 5, "label": "Salti (modo «numero fisso»)"},
    "llm.context.max_depth": {"type": "int", "min": 1, "max": 5, "label": "Salti al massimo (modo «per coesione»)"},
    "llm.context.min_score": {"type": "float", "min": 0, "max": 1, "label": "Coesione minima (modo «per coesione»)"},
    "llm.workers": {"type": "int", "min": 1, "max": 32, "label": "Domande al modello insieme (1 se il suo server ne serve una per volta)"},
    "llm.packet_lines": {"type": "int", "min": 0, "max": 2000, "label": "Funzioni vicine riviste insieme fino a queste righe (0 = una per volta)"},
    "llm.lenses_per_call": {"type": "int", "min": 0, "max": 20, "label": "Cose da cercare in una domanda sola (0 = tutte insieme)"},
    "llm.json_mode": {"type": "bool", "label": "Chiedi al server risposte in JSON (solo se lo sa fare)"},
    "analyzers.patterns.similarity": {"type": "float", "min": 0.4, "max": 1, "label": "Quanto devono somigliarsi due funzioni (1 = uguali)"},
    "analyzers.patterns.min_lines": {"type": "int", "min": 3, "max": 200, "label": "Funzioni quasi uguali: da queste righe in su"},
    "analyzers.patterns.min_branches": {"type": "int", "min": 3, "max": 100, "label": "Catene di confronti: da questi rami in su"},
    "analyzers.orphans.history": {"type": "bool", "label": "Cerca nella storia di git quando una funzione è stata scollegata"},
    "analyzers.coverage.min_total": {"type": "float", "min": 0, "max": 100, "label": "Copertura minima di tutto il progetto, in % (0 = non controllare)"},
    "analyzers.coverage.min_changed": {"type": "float", "min": 0, "max": 100, "label": "Copertura minima delle righe cambiate, in % (0 = non controllare)"},
    "testgen.max_units": {"type": "int", "min": 1, "max": 200, "label": "Test scritti al massimo per volta"},
    "fixes.min_severity": {"enum": SEV, "label": "Proponi una modifica da questa gravità"},
    "fixes.redo": {"type": "bool", "label": "Rifai da sole le proposte superate da una modifica applicata"},
    "fixes.join_max_lines": {"type": "int", "min": 20, "max": 5000, "label": "Righe al massimo di una modifica che unisce più problemi"},
    "fixes.join_max_problems": {"type": "int", "min": 1, "max": 100, "label": "Problemi al massimo risolti insieme"},
    "fixes.max_files": {"type": "int", "min": 1, "max": 100, "label": "File al massimo toccati da una modifica"},
    "fixes.new_calls": {"type": "bool", "label": "Controlla che le funzioni di sistema o di libreria nuove vadano bene sui sistemi del programma"},
    "fixes.blind": {"type": "bool", "label": "Fai spiegare le righe vecchie a chi non sa della modifica, e controlla che il loro scopo resti"},
    "fixes.worse": {"type": "bool", "label": "Cerca che cosa peggiora con la modifica per chi usa quel codice"},
    "fixes.read_first": {"type": "bool", "label": "Prima di correggere ricontrolla le segnalazioni mai ricontrollate"},
    "fixes.commit": {"type": "bool", "label": "Applicare una correzione fa anche il suo commit"},
    "fixes.commit_branch": {"type": "str", "label": "Ramo di quei commit ({date} = la data di oggi; vuoto = il ramo in cui sei)"},
    "fixes.commit_files": {"type": "int", "min": 1, "max": 1000, "label": "File al massimo nel commit di una regola: oltre, un commit per cartella"},
    "fixes.commit_footer": {"type": "str", "label": "Righe in fondo ai commit delle correzioni"},
    "fixes.verify": {"type": "bool", "label": "Prova le correzioni in una copia temporanea"},
    "fixes.impact": {"type": "bool", "label": "Dopo la correzione guarda uno per uno i punti che usano ciò che cambia"},
    "llm.context.reach": {"type": "int", "min": 0, "max": 200, "label": "Fin dove arriva il codice: quanti punti del progetto mostrare al modello"},
    "fixes.repairs": {"type": "int", "min": 0, "max": 10, "label": "Quante volte il modello rifà da solo una correzione che non supera le prove"},
    "fixes.proof": {"type": "bool", "label": "Dimostra ogni errore con un test che fallisce prima e passa dopo"},
    "fixes.most_parameters": {"type": "int", "min": 0, "max": 50, "label": "Valori al massimo di una funzione creata solo per semplificare (0 = nessun tetto)"},
    "fixes.related_tests": {"type": "int", "min": 1, "max": 200, "label": "File di test eseguiti per ogni correzione"},
    "bulk.formal": {"type": "bool", "label": "Nel blocco: le correzioni formali degli strumenti"},
    "bulk.proved": {"type": "bool", "label": "Nel blocco: le modifiche del modello verificate"},
    "bulk.ruff_rules": {"type": "str", "label": "Regole di Ruff in più, solo per il blocco"},
    "bulk.skip_rules": {"type": "str", "label": "Regole da non mettere mai nel blocco"},
    "bulk.tests": {"enum": ["related", "all", "never"], "label": "Test con cui si prova il blocco"},
    "bulk.tests_per_file": {"type": "int", "min": 1, "max": 50, "label": "File di test per ogni file toccato dal blocco"},
    "fixes.run_tests": {"enum": ["auto", "never"], "label": "Esegui i test nella verifica"},
    "spec.enabled": {"type": "bool", "label": "Usa reviews.md"},
    "spec.max_steps": {"type": "int", "min": 1, "max": 20, "label": "Sessioni al massimo ricavate da reviews.md"},
}


def _get(d: dict, dotted: str):
    for k in dotted.split("."):
        d = d.get(k, {}) if isinstance(d, dict) else {}
    return d


def _set(d: dict, dotted: str, value) -> None:
    keys = dotted.split(".")
    for k in keys[:-1]:
        d = d.setdefault(k, {})
    d[keys[-1]] = value


def _check(key: str, value, rule: dict, lenses: set[str]):
    """Valore normalizzato, o ValueError con il motivo."""
    if key == "llm.lenses":
        if not isinstance(value, list) or not all(isinstance(x, str) and x in lenses for x in value):
            raise ValueError("lenti sconosciute")
        return value
    if "enum" in rule:
        if value not in rule["enum"]:
            raise ValueError(f"valori ammessi: {', '.join(rule['enum'])}")
        return value
    t = rule["type"]
    if t == "bool":
        if not isinstance(value, bool):
            raise ValueError("serve vero/falso")
        return value
    if t in ("int", "float"):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("serve un numero")
        v = int(value) if t == "int" else float(value)
        if not (rule["min"] <= v <= rule["max"]):
            raise ValueError(f"tra {rule['min']} e {rule['max']}")
        return v
    if t == "str":
        if not isinstance(value, str) or len(value) > 2000:
            raise ValueError("serve un testo")
        return value.strip()
    raise ValueError("regola sconosciuta")


def register(app: FastAPI, repo: Path, ctx, fail) -> None:
    graph_cache: dict = {}

    # ------------------------------------------------------------------ testo delle lenti
    def _lens_file(lens_id: str) -> Path:
        if not re.fullmatch(r"[a-z0-9_-]{1,40}", lens_id) or lens_id not in load_lenses(repo):
            fail(404, "lente sconosciuta")
        return repo / ".aigit" / "lenses" / f"{lens_id}.md"

    @app.get("/api/lenses/{lens_id}")
    def lens_get(lens_id: str, c=Depends(ctx)):
        from ..llm.lenses import BUILTIN
        mine = _lens_file(lens_id)
        base = BUILTIN / f"{lens_id}.md"
        src = mine if mine.is_file() else base
        if not src.is_file():
            fail(404, "questa lente esiste solo nel progetto ma il file non c'e' piu'")
        return {"id": lens_id, "text": src.read_text(encoding="utf-8").replace("\r\n", "\n"), "override": mine.is_file(), "has_default": base.is_file()}

    @app.put("/api/lenses/{lens_id}")
    def lens_put(lens_id: str, body: dict = Body(...), c=Depends(ctx)):
        from ..llm.lenses import parse_text
        mine = _lens_file(lens_id)
        text = body.get("text")
        if not isinstance(text, str) or len(text) > 30_000:
            fail(422, "testo non valido o troppo grande")
        try:
            lens = parse_text(text.replace("\r\n", "\n"), f"{lens_id}.md")
        except ValueError as e:
            fail(422, str(e))
        if lens.id != lens_id:
            fail(422, f"l'id nell'intestazione e' «{lens.id}»: deve restare «{lens_id}»")
        mine.parent.mkdir(parents=True, exist_ok=True)
        mine.write_bytes(text.replace("\r\n", "\n").encode("utf-8"))
        return {"saved": True, "override": True}

    @app.delete("/api/lenses/{lens_id}")
    def lens_reset(lens_id: str, c=Depends(ctx)):
        """Toglie la versione del progetto e torna a quella predefinita (se la lente e' solo del progetto non si tocca)."""
        from ..llm.lenses import BUILTIN
        mine = _lens_file(lens_id)
        if not (BUILTIN / f"{lens_id}.md").is_file():
            fail(409, "questa lente esiste solo nel progetto: non ha una versione predefinita da ripristinare")
        mine.unlink(missing_ok=True)
        return {"override": False}

    # ------------------------------------------------------------------ scelta dello scope
    @app.get("/api/git/refs")
    def refs(c=Depends(ctx)):
        cfg, _ = c
        log = gitutil.git(repo, "log", "--pretty=format:%h%x1f%s%x1f%cr", "-n", "30", check=False)
        commits = [dict(zip(("sha", "subject", "when"), l.split("\x1f"))) for l in log.splitlines() if l]
        branches = [b.strip() for b in gitutil.git(repo, "branch", "--format=%(refname:short)", check=False).splitlines() if b.strip()]
        skip = set(cfg["paths"]["exclude"])
        dirs = sorted({f.split("/")[0] for f in gitutil.tracked_files(repo) if "/" in f and f.split("/")[0] not in skip})
        try:
            staged = len(gitutil.changed_files(repo, staged=True))
        except Exception:  # noqa: BLE001
            staged = 0
        return {"commits": commits, "branches": branches, "dirs": dirs, "staged": staged,
                "branch": gitutil.current_branch(repo)}

    def build_scope(spec: str, cfg: dict):
        kind, _, arg = spec.partition(":")
        if kind not in ("staged", "range", "commit", "dir", "module", "all"):
            raise ValueError("tipo di scope sconosciuto")
        if kind in ("range", "commit") and (not arg or arg.startswith("-") or not _REF.match(arg)):
            raise ValueError("riferimento git non valido")
        if kind in ("dir", "module"):
            for one in arg.split(","):                                  # una o piu' cartelle, con tutto quello che contengono
                p = (repo / one.strip()).resolve()
                if not one.strip() or not p.is_relative_to(repo.resolve()) or not p.is_dir():
                    raise ValueError("cartella non valida")
        try:
            return scopemod.build(repo, kind, arg, cfg["paths"]["exclude"])
        except Exception as e:  # noqa: BLE001
            raise ValueError(f"scope non valido: {e}") from e

    @app.get("/api/scope")
    def scope_preview(spec: str, c=Depends(ctx)):
        cfg, _ = c
        try:
            sc = build_scope(spec, cfg)
        except ValueError as e:
            fail(422, str(e))
        lines = None if sc.lines is None else sum(len(v) for v in sc.lines.values())
        return {"label": sc.label, "files": len(sc.files), "changed_lines": lines, "sample": sc.files[:12]}

    from . import work_api
    work_api.register(app, repo, ctx, fail, build_scope, lambda k, v: _check(k, v, SETTINGS.get(k, {}), set(load_lenses(repo))))

    # ------------------------------------------------------------------ impostazioni
    def _settings_view(cfg: dict, store: Store) -> dict:
        gw = LlmGateway(cfg, store)
        catalog = load_lenses(repo)
        enabled = set(cfg["llm"].get("lenses", []))
        roles = []
        for r in ROLES:
            ok, why = gw.available(r)
            roles.append({"role": r, "ok": ok, "detail": why})
        providers, assigned = [], {}
        try:
            from llmswitch.providers import TYPES
            from ..llm.gateway import _is_local
            reg = gw.registry
            raw = {p.get("id"): p for p in reg.load().get("providers", [])}
            providers = [{"id": p["id"], "type": p["type"], "model": p.get("model", ""),
                          "local": _is_local(raw.get(p["id"], {}), TYPES.get(p["type"], {}))}
                         for p in reg.public()["providers"]]
            assigned = {r: (reg.provider_for(r) or {}).get("id", "") for r in ROLES}
        except Exception:  # noqa: BLE001
            pass
        return {"values": {k: _get(cfg, k) for k in SETTINGS},
                "schema": {k: {kk: vv for kk, vv in v.items()} for k, v in SETTINGS.items()},
                "lenses": [{"id": l.id, "name": l.name, "category": l.category, "blocking": l.blocking,
                            "source": l.source, "enabled": l.id in enabled} for l in catalog.values()],
                "analyzers": {n: {"enabled": a.get("enabled", True), "blocking_from": a.get("blocking_from", cfg["gate"]["block_from"])}
                              for n, a in cfg["analyzers"].items()},
                "roles": roles, "providers": providers, "assigned": assigned, "hooks": hooks.status(repo)}

    @app.get("/api/settings")
    def settings_get(c=Depends(ctx)):
        return _settings_view(*c)

    @app.put("/api/settings")
    def settings_put(body: dict = Body(...), c=Depends(ctx)):
        cfg, store = c
        changes = body.get("changes")
        if not isinstance(changes, dict) or not changes:
            fail(422, "nessuna modifica")
        lens_ids = set(load_lenses(repo))
        errors, ok = {}, {}
        for key, value in changes.items():
            try:
                if key == "llm.lenses":
                    ok[key] = _check(key, value, {}, lens_ids)
                elif key in SETTINGS:
                    ok[key] = _check(key, value, SETTINGS[key], lens_ids)
                elif key.startswith("analyzers."):
                    _, name, field = (key.split(".") + ["", ""])[:3]
                    if name not in cfg["analyzers"] or field not in ("enabled", "blocking_from"):
                        raise ValueError("analizzatore o campo sconosciuto")
                    ok[key] = _check(key, value, {"type": "bool"} if field == "enabled" else {"enum": SEV}, lens_ids)
                else:
                    raise ValueError("impostazione non modificabile da qui")
            except ValueError as e:
                errors[key] = str(e)
        if errors:
            fail(422, "; ".join(f"{k}: {v}" for k, v in errors.items()))
        path = cfgmod.config_path(repo)
        data = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
        data = data or {}
        for k, v in ok.items():
            _set(data, k, v)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
        return _settings_view(cfgmod.load(repo), store)

    @app.post("/api/hooks")
    def hooks_post(body: dict = Body(...)):
        name, action = body.get("name"), body.get("action")
        if name not in ("pre-push", "pre-commit") or action not in ("install", "uninstall"):
            fail(422, "hook o azione non valida")
        if action == "install":
            hooks.install(repo, name)
        else:
            hooks.uninstall(repo, name)
        return hooks.status(repo)

    # ------------------------------------------------------------------ provider LLM dalla pagina (il segreto entra, non esce mai)
    _PID = re.compile(r"^[A-Za-z0-9_.-]{1,40}$")

    def _registry(cfg, store):
        try:
            return LlmGateway(cfg, store).registry
        except Exception as e:  # noqa: BLE001
            fail(422, f"{type(e).__name__}: {e}")

    @app.get("/api/llm/types")
    def llm_types(c=Depends(ctx)):
        from llmswitch.providers import TYPES
        from ..llm.gateway import _is_local
        return {"types": [{"type": k, "label": v.get("label", k), "local": _is_local({"type": k}, v), "auth": v.get("auth", ""),
                           "base_url": v.get("base_url", ""), "key_env": v.get("key_env", ""), "note": str(v.get("note", ""))[:200]}
                          for k, v in TYPES.items()]}

    @app.post("/api/llm/providers")
    def llm_add(body: dict = Body(...), c=Depends(ctx)):
        """Aggiunge un provider al registro locale di aigit (fuori dal repository). La chiave si salva ma non si rimanda mai indietro."""
        from llmswitch.providers import TYPES
        cfg, store = c
        typ = body.get("type")
        if typ not in TYPES:
            fail(422, "tipo di provider sconosciuto")
        prov = {"type": typ, "model": str(body.get("model") or "")[:120]}
        url = str(body.get("base_url") or "").strip()
        if url:
            if not re.match(r"^https?://[^\s]+$", url) or len(url) > 300:
                fail(422, "l'indirizzo deve iniziare con http:// o https://")
            prov["base_url"] = url
        elif typ in ("openai_compat", "anthropic_compat") and not TYPES[typ].get("base_url"):
            fail(422, "per questo tipo l'indirizzo e' obbligatorio")
        key = body.get("api_key")
        if key:
            if not isinstance(key, str) or len(key) > 500 or any(ch.isspace() for ch in key):
                fail(422, "chiave non valida")
            prov["api_key"] = key
        if body.get("id"):
            if not isinstance(body["id"], str) or not _PID.match(body["id"]):
                fail(422, "id non valido (lettere, numeri, . _ -)")
            prov["id"] = body["id"]
        roles = body.get("roles") or []
        if not isinstance(roles, list) or any(r not in ROLES for r in roles):
            fail(422, "ruoli sconosciuti")
        reg = _registry(cfg, store)
        try:
            added = reg.add(prov)
            for r in roles:
                reg.assign(r, added["id"])
        except Exception as e:  # noqa: BLE001
            fail(422, f"{type(e).__name__}: {e}")
        from ..llm.gateway import _is_local
        return {"id": added.get("id"), "cloud": not _is_local(prov, TYPES[typ]),
                "consent": bool(cfg["llm"].get("cloud_consent"))}

    @app.delete("/api/llm/providers/{pid}")
    def llm_remove(pid: str, c=Depends(ctx)):
        cfg, store = c
        reg = _registry(cfg, store)
        if pid not in [p["id"] for p in reg.public()["providers"]]:
            fail(404, "provider sconosciuto")
        reg.remove(pid)
        return {"removed": pid}

    @app.post("/api/llm/test")
    def llm_test(body: dict = Body(...), c=Depends(ctx)):
        """Una chiamata minima («rispondi ok»): niente codice del progetto. Vale anche per i provider cloud solo se hai dato il consenso."""
        cfg, store = c
        role = body.get("role")
        if role not in ROLES:
            fail(422, "ruolo sconosciuto")
        try:
            r = LlmGateway(cfg, store).complete(role, "You answer with a single word.", "Reply with the single word: ok", use_cache=False, max_tokens=64)
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": f"{type(e).__name__}: {e}"[:400]}
        return {"ok": True, "model": r.model, "provider": r.provider, "seconds": round(r.seconds, 1), "answer": str(r.text)[:80]}

    @app.post("/api/llm/assign")
    def llm_assign(body: dict = Body(...), c=Depends(ctx)):
        cfg, store = c
        role, prov = body.get("role"), body.get("provider")
        if role not in ROLES:
            fail(422, "ruolo sconosciuto")
        try:
            reg = LlmGateway(cfg, store).registry
            if prov not in [p["id"] for p in reg.public()["providers"]]:
                fail(422, "provider sconosciuto")
            reg.assign(role, prov)
        except Exception as e:  # noqa: BLE001
            if getattr(e, "status_code", None):
                raise
            fail(422, f"{type(e).__name__}: {e}")
        return _settings_view(cfg, store)

    # ------------------------------------------------------------------ librerie
    def _deps_rows(store: Store, cfg: dict, recheck: bool, only=None) -> list[dict]:
        from ..deps import check_dependencies, inventory
        cfg = {**cfg, "deps": {**cfg["deps"], "mode": cfg["deps"]["mode"] if recheck else "cache-only"}}
        inv = inventory(repo, exclude=tuple(cfg["paths"]["exclude"]))
        res = check_dependencies(store, inv, cfg, recheck=recheck, only=only)
        versions: dict[tuple, set] = {}
        for r in res:
            versions.setdefault((r.dep.ecosystem, r.dep.name), set()).add(r.dep.version)
        rows = [{"ecosystem": r.dep.ecosystem, "name": r.dep.name, "version": r.dep.version or "", "file": r.dep.file,
                 "direct": getattr(r.dep, "direct", None), "status": r.status, "from_cache": r.from_cache,
                 "checked_at": r.checked_at, "kev": r.kev, "max_severity": r.max_severity, "note": r.note,
                 "versions": len(versions[(r.dep.ecosystem, r.dep.name)]),
                 "vulns": [{"id": v["id"], "severity": v.get("effective", v["severity"]), "kev": v.get("kev", False), "exploit": v.get("exploit", []),
                            "fixed": v.get("fixed", []), "summary": str(v.get("summary", ""))[:160]} for v in r.vulns]}
                for r in res]
        order = {"vulnerable": 0, "error": 1, "unverified": 2, "clean": 3}
        return sorted(rows, key=lambda r: (order.get(r["status"], 9), -r["max_severity"], r["name"], r["version"]))

    @app.get("/api/deps")
    def deps_get(c=Depends(ctx)):
        cfg, store = c
        return {"ttl_days": cfg["deps"]["ttl_days"], "mode": cfg["deps"]["mode"], "items": _deps_rows(store, cfg, False)}

    @app.post("/api/deps/recheck")
    def deps_recheck(body: dict = Body(default={}), c=Depends(ctx)):
        cfg, store = c
        only = None
        if body.get("name"):
            from ..deps import inventory
            inv = inventory(repo, exclude=tuple(cfg["paths"]["exclude"]))
            only = {d.key for d in inv if d.name == body["name"] and (not body.get("version") or d.version == body["version"])}
            if not only:
                fail(404, "libreria non trovata")
        return {"ttl_days": cfg["deps"]["ttl_days"], "mode": cfg["deps"]["mode"], "items": _deps_rows(store, cfg, True, only)}

    # ------------------------------------------------------------------ codice collegato a un problema
    def _graph(cfg: dict) -> CodeGraph:
        head = gitutil.git(repo, "rev-parse", "HEAD", check=False).strip()
        key = (head, round(time.time() / 90))
        if graph_cache.get("key") != key:
            graph_cache.update(key=key, graph=CodeGraph.build(repo, gitutil.tracked_files(repo), cfg["paths"]["exclude"]))
        return graph_cache["graph"]

    @app.get("/api/findings/{finding_id}/related")
    def related(finding_id: int, mode: str = "", depth: int | None = None, c=Depends(ctx)):
        cfg, store = c
        f = store.get_finding(finding_id)
        if f is None:
            fail(404, "finding inesistente")
        if mode not in ("", "auto", "depth") or (depth is not None and not 0 <= depth <= 5):
            fail(422, "modo o profondità non validi")
        if not f["file"] or not (repo / f["file"]).is_file():
            return {"items": [], "note": "il finding non punta a un file del progetto"}
        line = f["line_start"] or 1
        units, _ = build_units(repo, [f["file"]], {f["file"]: {line}}, max_lines=int(cfg["llm"].get("max_unit_lines", 150)),
                               max_units=1)
        if not units:
            return {"items": [], "note": "nessuna unità di codice attorno alla riga"}
        u = units[0]
        uses = reach.reach(repo, _graph(cfg), u.file, u.start, u.end, most=80)
        items = ctxmod.expand(_graph(cfg), repo, u.file, u.start, u.end, cfg, mode=mode or None, depth=depth)
        return {"unit": {"file": u.file, "start": u.start, "end": u.end, "symbol": u.symbol}, "uses": reach.rows(repo, uses), "more": uses.more,
                "items": [{"file": r.file, "start": r.start, "end": r.end, "symbol": r.symbol, "kind": r.kind,
                           "relation": r.relation, "hop": r.depth, "score": r.score, "text": r.text} for r in items]}

    # ------------------------------------------------------------------ export e confronto
    @app.get("/api/reviews/{review_id}/export")
    def export_review(review_id: int, format: str = "html", c=Depends(ctx)):
        cfg, store = c
        if format not in ("md", "html", "pdf", "sarif", "json", "bundle"):
            fail(422, "formato non valido")
        if store.db.execute("SELECT 1 FROM review WHERE id=?", (review_id,)).fetchone() is None:
            fail(404, "review inesistente")
        try:
            files = exp.export(store, review_id, cfg, format)
        except exp.ExportError as e:
            fail(422, str(e))
        main = files[-1] if format == "bundle" else files[0]
        return FileResponse(main, filename=main.name)

    @app.get("/api/reviews/{a}/compare/{b}")
    def compare(a: int, b: int, c=Depends(ctx)):
        _, store = c
        ra, rb = store.finding_dicts(a), store.finding_dicts(b)
        if not ra and store.db.execute("SELECT 1 FROM review WHERE id=?", (a,)).fetchone() is None:
            fail(404, "review inesistente")
        fa, fb = {x["fingerprint"]: x for x in ra}, {x["fingerprint"]: x for x in rb}

        def brief(x: dict) -> dict:
            return {"id": x["id"], "severity_label": Severity(x["severity"]).label, "file": x["file"], "line": x["line_start"],
                    "rule": f"{x['source']}:{x['rule_id']}", "message": x["message"], "status": x["status"]}
        return {"a": a, "b": b, "new": [brief(fb[k]) for k in fb if k not in fa],
                "fixed": [brief(fa[k]) for k in fa if k not in fb],
                "same": [brief(fb[k]) for k in fb if k in fa]}
