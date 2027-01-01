"""Archivio SQLite per repository (`.aigit/aigit.db`): review, finding, stato delle librerie."""
from __future__ import annotations

import hashlib
import contextlib
import json
import sqlite3
import threading
import time
import zlib
from pathlib import Path

from .models import STATUS_OPEN, Finding, Severity

SCHEMA = """
CREATE TABLE IF NOT EXISTS review(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  scope TEXT NOT NULL, ref_range TEXT, started REAL, finished REAL,
  status TEXT, blocked INTEGER DEFAULT 0, summary TEXT
);
CREATE TABLE IF NOT EXISTS finding(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  review_id INTEGER NOT NULL REFERENCES review(id),
  fingerprint TEXT, source TEXT, rule_id TEXT, category TEXT, severity INTEGER,
  confidence REAL, file TEXT, line_start INTEGER, line_end INTEGER,
  message TEXT, evidence TEXT, on_changed_line INTEGER, blocking INTEGER DEFAULT 0,
  status TEXT DEFAULT 'open', extra TEXT
);
CREATE INDEX IF NOT EXISTS ix_finding_review ON finding(review_id);
CREATE INDEX IF NOT EXISTS ix_finding_fp ON finding(fingerprint);
CREATE TABLE IF NOT EXISTS llm_cache(
  key TEXT PRIMARY KEY, role TEXT, model TEXT, created REAL, response TEXT,
  prompt_tokens INTEGER, completion_tokens INTEGER
);
CREATE TABLE IF NOT EXISTS llm_call(
  id INTEGER PRIMARY KEY AUTOINCREMENT, review_id INTEGER, role TEXT, lens TEXT, model TEXT, provider TEXT,
  cached INTEGER, prompt_tokens INTEGER, completion_tokens INTEGER, seconds REAL, ok INTEGER, error TEXT, created REAL
);
-- Stato di una finding per fingerprint: sopravvive tra review (falsi positivi, rinvii, rischio accettato).
CREATE TABLE IF NOT EXISTS finding_state(
  fingerprint TEXT PRIMARY KEY, status TEXT NOT NULL, note TEXT, expires REAL, updated REAL
);
-- Correzioni proposte (anche su piu' file): `base` e `result` dicono i file prima e dopo; nulla tocca il progetto
-- finche' non e' `applied`.
CREATE TABLE IF NOT EXISTS fix(
  id INTEGER PRIMARY KEY AUTOINCREMENT, review_id INTEGER, fingerprint TEXT, file TEXT, line INTEGER,
  model TEXT, created REAL, status TEXT DEFAULT 'proposed', verification TEXT, explanation TEXT,
  files TEXT, edits TEXT, diff TEXT, checks TEXT,
  overrides TEXT DEFAULT '{}', applied_files TEXT DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS ix_fix_fp ON fix(fingerprint);
-- Il testo dei file com'era quando un problema e' stato visto o una correzione calcolata, indicizzato per contenuto.
-- I commit fatti da aigit. undone: il commit che lo annulla.
CREATE TABLE IF NOT EXISTS made_commit(sha TEXT PRIMARY KEY, created REAL, branch TEXT, subject TEXT, files TEXT, problems TEXT, fixes TEXT, undone TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS source(sha TEXT PRIMARY KEY, text BLOB);
-- Ogni problema una volta sola, con il posto in cui sta: righe di QUELLA versione del file (places.py calcola dove sono oggi).
CREATE TABLE IF NOT EXISTS problem(
  id INTEGER PRIMARY KEY AUTOINCREMENT, fingerprint TEXT UNIQUE, source TEXT, rule_id TEXT, file TEXT, sha TEXT,
  line_start INTEGER, line_end INTEGER, symbol TEXT, evidence TEXT, first_review INTEGER, last_review INTEGER, alive INTEGER DEFAULT 1
);
CREATE INDEX IF NOT EXISTS ix_problem_file ON problem(file);
-- Piano di review ricavato da reviews.md: l'LLM divide le richieste in sessioni separate; si rifa quando il file cambia.
CREATE TABLE IF NOT EXISTS review_plan(
  id INTEGER PRIMARY KEY AUTOINCREMENT, spec_hash TEXT, created REAL, model TEXT, source TEXT, steps TEXT, ignored TEXT
);
-- Verifica delle librerie: chiave (ecosistema, nome, versione, fonte); non si rifa finche' valida.
CREATE TABLE IF NOT EXISTS dep_check(
  ecosystem TEXT, name TEXT, version TEXT, source TEXT,
  status TEXT, checked_at REAL, db_stamp TEXT, max_severity INTEGER, kev INTEGER DEFAULT 0,
  epss REAL, exploit_public INTEGER DEFAULT 0, fixed_in TEXT, result TEXT,
  PRIMARY KEY(ecosystem, name, version, source)
);
"""

# overrides: testo a mano per file. members: i fingerprint che risolve. base/result: file -> versione (tabella source) prima e dopo; None = file nuovo.
# seen: il codice su cui si basa, [file, versione, inizio, fine, 1 se e' quello da correggere]. guidance: le indicazioni della persona, in ordine.
# replaces: la versione precedente. commit_line: il titolo per il commit. recheck: riadattata a un codice diverso da quello su cui e' stata provata.
FIX_COLUMNS = {"overrides": "TEXT DEFAULT '{}'", "applied_files": "TEXT DEFAULT '[]'", "members": "TEXT DEFAULT '[]'", "base": "TEXT DEFAULT '{}'",
               "result": "TEXT DEFAULT '{}'", "seen": "TEXT DEFAULT '[]'", "guidance": "TEXT DEFAULT '[]'", "replaces": "INTEGER DEFAULT 0",
               "reason": "TEXT DEFAULT ''", "recheck": "INTEGER DEFAULT 0", "commit_line": "TEXT DEFAULT ''"}
_JSON = ("overrides", "applied_files", "files", "checks", "members", "base", "result", "seen", "guidance")


class _Shared(sqlite3.Connection):
    """Una connessione usata da piu' thread: un'istruzione per volta, altrimenti due che scrivono insieme aprono due transazioni."""
    def __init__(self, *a, **kw):
        self._turn, self._made = threading.RLock(), set()
        super().__init__(*a, **kw)

    def execute(self, *a):
        with self._turn:
            return super().execute(*a)

    def executemany(self, *a):
        with self._turn:
            return super().executemany(*a)

    def commit(self):
        with self._turn:
            super().commit()

    def tables(self, script: str) -> None:
        """Le tabelle di una parte dell'archivio, create una volta per connessione."""
        with self._turn:
            if script not in self._made:
                super().executescript(script)
                self._made.add(script)


class Store:
    def __init__(self, repo: Path):
        self.repo = repo
        d = repo / ".aigit"
        d.mkdir(exist_ok=True)
        gi = d / ".gitignore"
        if not gi.exists():
            gi.write_text("aigit.db*\nreports/\ncache/\nruns/\n", encoding="utf-8")
        # il server della GUI crea lo Store in un thread e lo usa/chiude in altri: ogni richiesta ha il SUO Store e lo usa una cosa alla volta,
        # senza questo meta' delle richieste parallele del browser rispondevano 500. Dentro un lavoro piu' domande al modello scrivono insieme: _Shared le mette in fila
        self.db = sqlite3.connect(d / "aigit.db", check_same_thread=False, timeout=120, factory=_Shared, isolation_level=None)          # ogni scrittura si chiude da sola: nessuna resta aperta mentre girano i test o il modello
        with contextlib.suppress(sqlite3.OperationalError):           # chi legge non ferma chi scrive, anche fra due processi; se un altro ha l'archivio aperto cambia la prossima volta
            self.db.execute("PRAGMA journal_mode=WAL").fetchone()
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.row_factory = sqlite3.Row
        self.db.tables(SCHEMA)
        columns = lambda: {r["name"] for r in self.db.execute("PRAGMA table_info(fix)")}          # noqa: E731
        if set(FIX_COLUMNS) - columns():                          # archivi creati prima di queste colonne
            self.db.execute("BEGIN IMMEDIATE")                    # due che aprono insieme: il secondo aspetta e trova gia' fatto
            for col in set(FIX_COLUMNS) - columns():
                self.db.execute(f"ALTER TABLE fix ADD COLUMN {col} {FIX_COLUMNS[col]}")
            self.db.commit()

    def close(self) -> None:
        self.db.close()

    # --- review / finding -------------------------------------------------
    def start_review(self, scope: str, ref_range: str = "") -> int:
        cur = self.db.execute(
            "INSERT INTO review(scope, ref_range, started, status) VALUES(?,?,?,?)",
            (scope, ref_range, time.time(), "running"))
        self.db.commit()
        return int(cur.lastrowid)

    def finish_review(self, review_id: int, blocked: bool, summary: dict) -> None:
        self.db.execute(
            "UPDATE review SET finished=?, status=?, blocked=?, summary=? WHERE id=?",
            (time.time(), "done", int(blocked), json.dumps(summary), review_id))
        self.db.commit()

    def add_finding(self, review_id: int, f: Finding, blocking: bool) -> int:
        state = self.finding_state(f.fingerprint)
        status = state["status"] if state else f.status
        cur = self.db.execute(
            """INSERT INTO finding(review_id, fingerprint, source, rule_id, category, severity, confidence,
               file, line_start, line_end, message, evidence, on_changed_line, blocking, status, extra)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (review_id, f.fingerprint, f.source, f.rule_id, f.category, int(f.severity), f.confidence,
             f.file, f.line_start, f.line_end, f.message, f.evidence, int(f.on_changed_line),
             int(blocking and status == STATUS_OPEN), status, json.dumps(f.extra)))
        f.status = status
        return int(cur.lastrowid)

    def last_static(self, files: list[str]) -> list[Finding]:
        """I finding degli strumenti statici dell'ultima review che li ha eseguiti, per questi file."""
        want = set(files)
        for r in self.db.execute("SELECT id, summary FROM review WHERE status='done' ORDER BY id DESC"):
            if "static" in json.loads(r["summary"] or "{}").get("steps", ()):
                rows = self.db.execute("SELECT * FROM finding WHERE review_id=? AND source NOT LIKE 'llm:%' AND source != 'deps'", (r["id"],))
                return [Finding(x["source"], x["rule_id"], x["category"], Severity(x["severity"]), x["message"], x["file"], x["line_start"], x["line_end"],
                                on_changed_line=bool(x["on_changed_line"]), fingerprint=x["fingerprint"], extra=json.loads(x["extra"] or "{}")) for x in rows if x["file"] in want and x["status"] == STATUS_OPEN]
        return []

    def findings(self, review_id: int, status: str | None = None) -> list[sqlite3.Row]:
        q, args = "SELECT * FROM finding WHERE review_id=?", [review_id]
        if status:
            q += " AND status=?"
            args.append(status)
        return self.db.execute(q + " ORDER BY severity DESC, file, line_start", args).fetchall()

    def finding_dicts(self, review_id: int) -> list[dict]:
        return [dict(r) | {"extra": json.loads(r["extra"] or "{}")} for r in self.findings(review_id)]

    def update_summary(self, review_id: int, **kw) -> None:
        row = self.db.execute("SELECT summary FROM review WHERE id=?", (review_id,)).fetchone()
        data = json.loads(row["summary"] or "{}") | kw
        self.db.execute("UPDATE review SET summary=? WHERE id=?", (json.dumps(data), review_id))
        self.db.commit()

    # --- cache e registro delle chiamate LLM ---------------------------------
    def llm_cache_get(self, key: str):
        return self.db.execute("SELECT * FROM llm_cache WHERE key=?", (key,)).fetchone()

    def llm_cache_put(self, key: str, role: str, model: str, response: str, pt: int, ct: int) -> None:
        self.db.execute("INSERT OR REPLACE INTO llm_cache VALUES(?,?,?,?,?,?,?)",
                        (key, role, model, time.time(), response, pt, ct))
        self.db.commit()

    def llm_log(self, review_id, role, lens, model, provider, cached, pt, ct, seconds, ok, error="") -> None:
        self.db.execute("INSERT INTO llm_call(review_id,role,lens,model,provider,cached,prompt_tokens,"
                        "completion_tokens,seconds,ok,error,created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                        (review_id, role, lens, model, provider, int(cached), pt, ct, seconds, int(ok), error, time.time()))
        self.db.commit()

    # --- correzioni proposte -------------------------------------------------
    def add_fix(self, review_id, fingerprint: str, file: str, line: int, p) -> int:
        """`p`: fixes.FixProposal."""
        row = {"review_id": review_id, "fingerprint": fingerprint, "file": file, "line": line, "model": p.model, "created": time.time(),
               "verification": p.verification, "explanation": p.explanation, "edits": json.dumps(p.edits), "diff": p.diff,
               "replaces": p.replaces, "commit_line": p.commit_line, **{k: json.dumps(getattr(p, k)) for k in ("files", "checks", "members", "base", "result", "seen", "guidance")}}
        cur = self.db.execute(f"INSERT INTO fix({','.join(row)}) VALUES({','.join('?' * len(row))})", tuple(row.values()))
        new = int(cur.lastrowid)
        for r in self.fixes_of(fingerprint) if p.members else []:            # per gli stessi problemi ne resta una sola da guardare
            if r["id"] != new and r["status"] in ("proposed", "stale", "obsolete") and set(json.loads(r["members"])) <= set(p.members):
                self.update_fix(r["id"], status="replaced", reason=f"rifatta come #{new}")
        return new

    def get_fix(self, fix_id: int) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM fix WHERE id=?", (fix_id,)).fetchone()

    def fixes(self, fingerprint: str | None = None) -> list[sqlite3.Row]:
        if fingerprint:
            return self.db.execute("SELECT * FROM fix WHERE fingerprint=? ORDER BY id DESC", (fingerprint,)).fetchall()
        return self.db.execute("SELECT * FROM fix ORDER BY id DESC").fetchall()

    def latest_fix(self, fingerprint: str) -> sqlite3.Row | None:
        """La correzione in vigore di un problema, da sola o insieme ad altri."""
        return next((r for r in self.fixes_of(fingerprint) if r["status"] not in ("discarded", "replaced")), None)

    def fixes_of(self, fingerprint: str) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM fix WHERE fingerprint=? OR members LIKE ? ORDER BY id DESC", (fingerprint, f'%"{fingerprint}"%')).fetchall()

    def update_fix(self, fix_id: int, **cols) -> None:
        allowed = {*_JSON, "diff", "verification", "status", "reason", "recheck", "explanation"}
        assert set(cols) <= allowed, set(cols) - allowed
        self.db.execute(f"UPDATE fix SET {', '.join(k + '=?' for k in cols)} WHERE id=?",
                        (*[json.dumps(v) if k in _JSON else v for k, v in cols.items()], fix_id))
        self.db.commit()

    # --- commit fatti da aigit --------------------------------------------------
    def add_commit(self, sha: str, branch: str, subject: str, files: list[str], problems: list[str], fixes: list[int]) -> None:
        self.db.execute("INSERT OR REPLACE INTO made_commit(sha,created,branch,subject,files,problems,fixes) VALUES(?,?,?,?,?,?,?)",
                        (sha, time.time(), branch, subject, *(json.dumps(x) for x in (files, problems, fixes))))

    def commits(self) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM made_commit ORDER BY created DESC").fetchall()

    def commit_problems(self, sha: str, problems: list[str]) -> None:
        self.db.execute("UPDATE made_commit SET problems=? WHERE sha LIKE ?", (json.dumps(problems), sha + "%"))

    def undone(self, sha: str, by: str) -> None:
        self.db.execute("UPDATE made_commit SET undone=? WHERE sha=?", (by, sha))

    # --- versioni dei file e indice dei problemi ------------------------------
    def keep_source(self, text: str) -> str:
        sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
        self.db.execute("INSERT OR IGNORE INTO source VALUES(?,?)", (sha, zlib.compress(text.encode("utf-8"))))
        return sha

    def source(self, sha: str) -> str:
        r = self.db.execute("SELECT text FROM source WHERE sha=?", (sha,)).fetchone()
        if r is None:
            raise ValueError("manca la versione del file su cui questa voce si basa")
        return zlib.decompress(r["text"]).decode("utf-8")

    def problem(self, fingerprint: str) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM problem WHERE fingerprint=?", (fingerprint,)).fetchone()

    def problems(self, alive: bool = True) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM problem" + (" WHERE alive=1" if alive else "") + " ORDER BY id").fetchall()

    def get_finding(self, finding_id: int) -> dict | None:
        r = self.db.execute("SELECT * FROM finding WHERE id=?", (finding_id,)).fetchone()
        return (dict(r) | {"extra": json.loads(r["extra"] or "{}")}) if r else None

    def finding_by_fp(self, fingerprint: str) -> dict | None:
        r = self.db.execute("SELECT * FROM finding WHERE fingerprint=? ORDER BY id DESC LIMIT 1", (fingerprint,)).fetchone()
        return (dict(r) | {"extra": json.loads(r["extra"] or "{}")}) if r else None

    def doubt(self, fingerprint: str, why: str) -> None:
        """Il modello, davanti al codice, dice che il problema non c'e': il parere si legge accanto al problema, che resta aperto finche' non decide la persona."""
        row = self.finding_by_fp(fingerprint)
        if row is not None:
            self.db.execute("UPDATE finding SET extra=? WHERE id=?", (json.dumps({**row["extra"], "judge": {"verdict": "refute", "reason": why[:400], "by": "fix"}}), row["id"]))
            self.db.commit()

    def judged(self, fingerprint: str, verdict: dict) -> None:
        """Il giudizio della seconda lettura accanto al problema; una confermata prende la gravita' che il giudice le da'."""
        row = self.finding_by_fp(fingerprint)
        if row is not None:
            level = int(Severity.parse(verdict["severity"])) if verdict["verdict"] == "confirm" and verdict.get("severity") else row["severity"]
            kept = {k: verdict[k] for k in ("verdict", "confidence", "reason", "case", "purpose", "effect", "restated", "keep", "gain", "work", "fact", "outside", "also", "checked") if verdict.get(k) not in (None, "", [])}
            self.db.execute("UPDATE finding SET extra=?, severity=? WHERE id=?", (json.dumps({**row["extra"], "judge": kept}), level, row["id"]))
            self.db.commit()

    def set_fix_status(self, fix_id: int, status: str) -> None:
        self.db.execute("UPDATE fix SET status=? WHERE id=?", (status, fix_id))
        self.db.commit()

    # --- piano di review (reviews.md) -----------------------------------------
    def add_plan(self, spec_hash: str, model: str, source: str, steps: list, ignored: list) -> int:
        cur = self.db.execute("INSERT INTO review_plan(spec_hash,created,model,source,steps,ignored) VALUES(?,?,?,?,?,?)",
                              (spec_hash, time.time(), model, source, json.dumps(steps), json.dumps(ignored)))
        self.db.commit()
        return int(cur.lastrowid)

    def latest_plan(self) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM review_plan ORDER BY id DESC LIMIT 1").fetchone()

    def latest_review(self) -> sqlite3.Row | None:
        """L'ultima review vera: una ricerca (pattern, funzioni scollegate, copertura) guarda una cosa sola e non dice com'è il progetto."""
        return self.db.execute("SELECT * FROM review WHERE json_extract(summary, '$.search') IS NULL ORDER BY id DESC LIMIT 1").fetchone()

    # --- stato per fingerprint (falso positivo, rinvio, rischio accettato) -----
    def finding_state(self, fingerprint: str) -> sqlite3.Row | None:
        row = self.db.execute("SELECT * FROM finding_state WHERE fingerprint=?", (fingerprint,)).fetchone()
        if row and row["expires"] and row["expires"] < time.time():
            return None
        return row

    def mark(self, fingerprint: str, status: str, note: str = "", expires: float | None = None) -> None:
        self.db.execute(
            "INSERT INTO finding_state(fingerprint,status,note,expires,updated) VALUES(?,?,?,?,?) "
            "ON CONFLICT(fingerprint) DO UPDATE SET status=excluded.status, note=excluded.note, "
            "expires=excluded.expires, updated=excluded.updated",
            (fingerprint, status, note, expires, time.time()))
        self.db.execute("UPDATE finding SET status=?, blocking=0 WHERE fingerprint=?", (status, fingerprint))
        self.db.commit()

    def clear_mark(self, fingerprint: str) -> None:
        self.db.execute("DELETE FROM finding_state WHERE fingerprint=?", (fingerprint,))
        self.db.execute("UPDATE finding SET status=? WHERE fingerprint=?", (STATUS_OPEN, fingerprint))
        self.db.commit()
