"""Dopo il push: aspetta che il remote raggiunga davvero lo SHA e solo allora decide cosa proporre sui ticket.

Git non ha un hook «dopo il push». L'hook pre-push avvia questo processo staccato (`aigit finalize`), che interroga il remote
(`git ls-remote`) finche' lo SHA non compare o finche' non scade il tempo. Come ogni altra cosa verso i ticket, qui si PIANIFICA soltanto:
niente parte senza l'approvazione dell'utente.
- Push arrivato: se il ramo ha una regola `tickets.on.merge_to.<ramo>` (es. main -> «Done»), le sue azioni vengono pianificate; di default solo se
  tutti i criteri del ticket risultano soddisfatti nell'ultima verifica.
- Push mai arrivato (rifiutato dal remote, rete assente): le azioni «push passato» ancora da approvare per quello SHA vengono messe da parte,
  cosi' non resta in coda un commento che dice «PASSATO» di un push che non c'e'.
"""
from __future__ import annotations

import json
import time

from .. import gitutil
from . import actions, db

ZERO = "0" * 40


def remote_sha(repo, remote: str, ref: str) -> str | None:
    out = gitutil.git(repo, "ls-remote", remote, ref, check=False)
    for line in out.splitlines():
        sha, _, name = line.partition("\t")
        if name.strip() == ref and len(sha) >= 40:
            return sha
    return None


def _all_satisfied(store, key: str) -> bool:
    r = store.db.execute("SELECT results FROM ticket_check WHERE key=? ORDER BY id DESC LIMIT 1", (key,)).fetchone()
    res = json.loads(r["results"]) if r else []
    return bool(res) and all(x.get("status") == "satisfied" for x in res)


def plan_merge(store, cfg: dict, *, sha: str, branch: str, keys: list[str]) -> list[int]:
    rule = ((cfg.get("tickets", {}).get("on") or {}).get("merge_to") or {}).get(branch)
    if not rule:
        return []
    ids: list[int] = []
    event = f"merge_to:{branch}"
    for key in keys:
        if rule.get("only_if_criteria_satisfied", True) and not _all_satisfied(store, key):
            continue
        if rule.get("comment"):
            text = f"aigit-review · {sha[:7]} e' arrivato su {branch}" + (" · criteri del ticket tutti soddisfatti" if _all_satisfied(store, key) else "")
            i = actions._add(store, 0, key, "comment", {"text": text}, f"commento su {key}: {text}", actions._idem(sha, event, key, "comment"), sha, event)
            ids += [i] if i else []
        if rule.get("transition"):
            i = actions._add(store, 0, key, "transition", {"to": rule["transition"]}, f"{key} → stato «{rule['transition']}» (arrivato su {branch})",
                             actions._idem(sha, event, key, "transition", rule["transition"]), sha, event)
            ids += [i] if i else []
        if rule.get("labels"):
            labels = [str(x) for x in rule["labels"]]
            i = actions._add(store, 0, key, "labels", {"labels": labels}, f"{key}: etichette {', '.join(labels)} (arrivato su {branch})",
                             actions._idem(sha, event, key, "labels", *labels), sha, event)
            ids += [i] if i else []
    return ids


def _set_watch(store, wid: int, status: str, note: str = "") -> None:
    store.db.execute("UPDATE push_watch SET status=?, finished=?, note=? WHERE id=?", (status, time.time(), note, wid))
    store.db.commit()


def watch(repo, store, cfg: dict, *, sha: str, remote: str, ref: str, keys: list[str], timeout: float | None = None,
          interval: float | None = None, sleep=time.sleep, clock=time.monotonic) -> dict:
    """Aspetta lo SHA sul remote. Ritorna {status: reached|timeout, planned: [...], note}. Mai solleva per colpa della rete."""
    db.ensure(store)
    f = cfg.get("tickets", {}).get("finalize", {})
    timeout = float(f.get("timeout_s", 300) if timeout is None else timeout)
    interval = float(f.get("interval_s", 5) if interval is None else interval)
    branch = ref.removeprefix("refs/heads/")
    cur = store.db.execute("INSERT INTO push_watch(sha, remote, ref, branch, keys, status, started) VALUES(?,?,?,?,?,?,?)",
                           (sha, remote, ref, branch, json.dumps(keys), "waiting", time.time()))
    store.db.commit()
    wid = int(cur.lastrowid)
    end = clock() + timeout
    while True:
        try:
            got = remote_sha(repo, remote, ref)
        except Exception:  # noqa: BLE001  (rete assente, remote irraggiungibile: si riprova fino alla scadenza)
            got = None
        if got == sha:
            planned = plan_merge(store, cfg, sha=sha, branch=branch, keys=keys)
            _set_watch(store, wid, "reached", f"{len(planned)} azioni pianificate" if planned else "")
            return {"status": "reached", "planned": planned, "note": ""}
        if clock() >= end:
            break
        sleep(interval)
    n = store.db.execute("UPDATE ticket_action SET status=?, error=? WHERE status=? AND head=? AND event='push_passed'",
                         (actions.SUPERSEDED, "il push non e' arrivato sul remote", actions.PLANNED, sha)).rowcount
    store.db.commit()
    note = f"lo SHA {sha[:7]} non e' comparso su {remote} {ref} entro {int(timeout)} s; {n} azioni «push passato» messe da parte"
    _set_watch(store, wid, "timeout", note)
    return {"status": "timeout", "planned": [], "note": note}


def history(store, limit: int = 20) -> list[dict]:
    db.ensure(store)
    return [{**dict(r), "keys": json.loads(r["keys"] or "[]")} for r in store.db.execute("SELECT * FROM push_watch ORDER BY id DESC LIMIT ?", (limit,))]
