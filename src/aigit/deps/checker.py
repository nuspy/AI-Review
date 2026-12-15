"""Verifica delle librerie con stato persistente: ogni (ecosistema, nome, versione) si controlla una volta
e non si rifa finche' lo stato e' valido; il ricontrollo resta sempre possibile (`recheck=True`)."""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path

from ..models import Finding, Severity
from . import sources
from .inventory import Dependency

SRC = "osv"          # chiave `source` della riga di cache: l'esito complessivo e' aggregato qui


@dataclass
class DepResult:
    dep: Dependency
    status: str                      # clean | vulnerable | unverified | error
    checked_at: float = 0.0
    from_cache: bool = False
    vulns: list[dict] = field(default_factory=list)
    note: str = ""

    @property
    def kev(self) -> bool:
        return any(v.get("kev") for v in self.vulns)

    @property
    def max_severity(self) -> int:
        return max((v["severity"] for v in self.vulns), default=0)


def _adjust(sev: int, kev: bool, epss: float | None, exploit: bool = False) -> int:
    """Gravita' effettiva: sfruttata attivamente (KEV) = critica; EPSS alto o un exploit pubblico (Exploit-DB) alzano di un livello."""
    if kev:
        return 4
    if (epss is not None and epss >= 0.5) or exploit:
        return min(sev + 1, 4)
    return sev


def _merge_aliases(vulns: list[dict]) -> list[dict]:
    """Lo stesso problema compare con id diversi (GHSA, PYSEC, CVE): si fondono se condividono un alias."""
    groups: list[tuple[set[str], dict]] = []
    for v in sorted(vulns, key=lambda x: (not x["id"].startswith("GHSA"), x["id"])):
        ids = set(v["aliases"]) | {v["id"]}
        for gids, entry in groups:
            if gids & ids:
                gids |= ids
                entry["also"].append(v["id"])
                entry["severity"] = max(entry["severity"], v["severity"])
                entry["fixed"] = sorted(set(entry["fixed"]) | set(v["fixed"]))
                entry["aliases"] = sorted(set(entry["aliases"]) | ids)
                if v.get("epss") is not None:
                    entry["epss"] = max(entry.get("epss") or 0, v["epss"])
                break
        else:
            groups.append((ids, {**v, "also": []}))
    return [e for _, e in groups]


def _valid(row, ttl_days: int, offline: bool) -> bool:
    if row is None or row["status"] == "error":
        return False
    if offline or ttl_days == 0:
        return True
    return time.time() - row["checked_at"] < ttl_days * 86400


def check_dependencies(store, deps: list[Dependency], cfg: dict, recheck: bool = False,
                       only: set[tuple[str, str, str]] | None = None) -> list[DepResult]:
    """`only` restringe il ricontrollo a certe chiavi (ecosistema, nome, versione); `recheck` forza la rete."""
    dcfg = cfg.get("deps", {})
    mode, ttl = dcfg.get("mode", "online"), int(dcfg.get("ttl_days", 14))
    offline = mode in ("offline", "cache-only")
    use = set(dcfg.get("sources", ["osv", "kev", "epss"]))
    cache_dir = store.repo / ".aigit" / "cache"

    keys = sorted({d.key for d in deps if d.version})
    rows = {k: store.db.execute("SELECT * FROM dep_check WHERE ecosystem=? AND name=? AND version=? AND source=?",
                                (*k, SRC)).fetchone() for k in keys}
    stale = [k for k in keys
             if (recheck and (only is None or k in only)) or not _valid(rows[k], ttl, offline)]
    errors: dict[tuple, str] = {}
    if stale and not offline and "osv" in use:
        try:
            fresh = sources.osv_query(stale)
        except ConnectionError as e:
            fresh, errors = {}, {k: str(e) for k in stale}
        cves = sorted({a for vs in fresh.values() for v in vs for a in [v["id"], *v.get("aliases", [])]
                       if a.startswith("CVE-")})
        epss = sources.epss_scores(cves) if "epss" in use and cves else {}
        for k, vulns in fresh.items():
            entries = []
            for v in vulns:
                sev, score = sources.severity_of(v)
                ids = [v["id"], *v.get("aliases", [])]
                entries.append({
                    "id": v["id"], "aliases": ids, "severity": sev, "cvss": score,
                    "summary": v.get("summary") or (v.get("details", "")[:160]),
                    "fixed": sources.fixed_versions(v, *[k[0], k[1]]),
                    "epss": max((epss[a] for a in ids if a in epss), default=None),
                })
            stamp = max((v.get("modified", "") for v in vulns), default="")
            store.db.execute(
                "INSERT INTO dep_check(ecosystem,name,version,source,status,checked_at,db_stamp,max_severity,"
                "kev,epss,fixed_in,result) VALUES(?,?,?,?,?,?,?,?,0,?,?,?) "
                "ON CONFLICT(ecosystem,name,version,source) DO UPDATE SET status=excluded.status,"
                "checked_at=excluded.checked_at,db_stamp=excluded.db_stamp,max_severity=excluded.max_severity,"
                "epss=excluded.epss,fixed_in=excluded.fixed_in,result=excluded.result",
                (*k, SRC, "vulnerable" if entries else "clean", time.time(), stamp,
                 max((e["severity"] for e in entries), default=0),
                 max((e["epss"] or 0 for e in entries), default=0),
                 ",".join(sorted({f for e in entries for f in e["fixed"]})), json.dumps(entries)))
            rows[k] = store.db.execute(
                "SELECT * FROM dep_check WHERE ecosystem=? AND name=? AND version=? AND source=?", (*k, SRC)).fetchone()
        store.db.commit()
    kev = sources.kev_set(cache_dir, offline=offline) if "kev" in use else set()
    edb = sources.exploitdb_map(cache_dir, offline=offline) if "exploitdb" in use else {}

    out: list[DepResult] = []
    for d in deps:
        if not d.version:
            out.append(DepResult(d, "unverified", note="versione non fissata (manca il lockfile o e' gestita da un BOM)"))
            continue
        row = rows.get(d.key)
        if row is None or (row["checked_at"] is None):
            out.append(DepResult(d, "error" if d.key in errors else "unverified",
                                 note=errors.get(d.key, "mai verificata (modalita' offline/cache-only)")))
            continue
        vulns = _merge_aliases(json.loads(row["result"] or "[]"))
        for v in vulns:
            v["kev"] = any(a in kev for a in v["aliases"])
            v["exploit"] = sorted({e for a in v["aliases"] for e in edb.get(a.upper(), [])})
            v["effective"] = _adjust(v["severity"], v["kev"], v.get("epss"), bool(v["exploit"]))
        fresh_now = d.key in stale and d.key not in errors
        out.append(DepResult(d, row["status"], row["checked_at"], from_cache=not fresh_now, vulns=vulns,
                             note=errors.get(d.key, "")))
    return out


def to_findings(results: list[DepResult], changed_files: set[str] | None = None) -> list[Finding]:
    """Un finding per ogni (libreria, advisory); il fingerprint non dipende dalla riga cosi' il
    «rischio accettato» sopravvive tra review."""
    out: list[Finding] = []
    for r in results:
        for v in r.vulns:
            fix = f" Risolta in: {', '.join(v['fixed'])}." if v["fixed"] else ""
            extra = f" [sfruttata attivamente: KEV]" if v.get("kev") else ""
            if v.get("exploit"):
                extra += f" [exploit pubblico: Exploit-DB {', '.join(str(e) for e in v['exploit'][:3])}]"
            f = Finding("deps", v["id"], "dependency", Severity(v.get("effective", v["severity"])),
                        f"{r.dep.name}@{r.dep.version} ({r.dep.ecosystem}): {v['summary']}.{fix}{extra}",
                        r.dep.file, 0, 0, evidence=json.dumps({"aliases": v["aliases"], "epss": v.get("epss"),
                                                              "cvss": v.get("cvss")}),
                        on_changed_line=changed_files is None or r.dep.file in changed_files,
                        extra={"ecosystem": r.dep.ecosystem, "name": r.dep.name, "version": r.dep.version,
                               "fixed": v["fixed"], "kev": bool(v.get("kev")), "exploit": v.get("exploit", []), "checked_at": r.checked_at})
            f.fingerprint = hashlib.sha1(
                f"deps|{r.dep.ecosystem}|{r.dep.name}|{r.dep.version}|{v['id']}".encode()).hexdigest()[:20]
            out.append(f)
    return out
