"""Fonti online di vulnerabilita': OSV.dev (base), CISA KEV (sfruttate), FIRST EPSS (probabilita').

Fuori dalla macchina vanno solo coordinate di pacchetto (ecosistema, nome, versione), mai codice.
"""
from __future__ import annotations

import json
import math
import time
import urllib.error
import urllib.request
from pathlib import Path

OSV_BATCH = "https://api.osv.dev/v1/querybatch"
OSV_VULN = "https://api.osv.dev/v1/vulns/{id}"
KEV_URL = "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"
EPSS_URL = "https://api.first.org/data/v1/epss?cve={cves}"
EXPLOITDB_URL = "https://gitlab.com/exploit-database/exploitdb/-/raw/main/files_exploits.csv"
UA = {"User-Agent": "aigit-review/0.1", "Content-Type": "application/json"}


def _http(url: str, body: dict | None = None, timeout: float = 30.0, retries: int = 2) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    last: Exception | None = None
    for i in range(retries + 1):
        try:
            req = urllib.request.Request(url, data=data, headers=UA, method="POST" if data else "GET")
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            last = e
            time.sleep(0.5 * (i + 1))
    raise ConnectionError(f"{url}: {last}")


# --- gravita' ---------------------------------------------------------------
_AV = {"N": .85, "A": .62, "L": .55, "P": .2}
_AC = {"L": .77, "H": .44}
_UI = {"N": .85, "R": .62}
_CIA = {"H": .56, "L": .22, "N": 0.0}


def _roundup(x: float) -> float:
    i = round(x * 100000)
    return i / 100000.0 if i % 10000 == 0 else (math.floor(i / 10000) + 1) / 10.0


def cvss3_score(vector: str) -> float | None:
    """Punteggio base CVSS 3.x da vettore; None se non e' 3.x."""
    if not vector.startswith("CVSS:3"):
        return None
    m = dict(p.split(":") for p in vector.split("/")[1:])
    try:
        changed = m["S"] == "C"
        pr = {"N": .85, "L": .68 if changed else .62, "H": .5 if changed else .27}[m["PR"]]
        iss = 1 - (1 - _CIA[m["C"]]) * (1 - _CIA[m["I"]]) * (1 - _CIA[m["A"]])
        impact = 7.52 * (iss - .029) - 3.25 * (iss - .02) ** 15 if changed else 6.42 * iss
        if impact <= 0:
            return 0.0
        expl = 8.22 * _AV[m["AV"]] * _AC[m["AC"]] * pr * _UI[m["UI"]]
        return _roundup(min((1.08 if changed else 1.0) * (impact + expl), 10))
    except KeyError:
        return None


def severity_from_score(score: float) -> int:
    """0 info, 1 low, 2 medium, 3 high, 4 critical (stessa scala di Severity)."""
    return 4 if score >= 9 else 3 if score >= 7 else 2 if score >= 4 else 1 if score > 0 else 0


_TEXT = {"LOW": 1, "MODERATE": 2, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}


def severity_of(vuln: dict) -> tuple[int, float | None]:
    for s in vuln.get("severity", []):
        sc = cvss3_score(s.get("score", ""))
        if sc is not None:
            return severity_from_score(sc), sc
    txt = str((vuln.get("database_specific") or {}).get("severity", "")).upper()
    return _TEXT.get(txt, 2), None   # senza dati: media, mai silenzio


def fixed_versions(vuln: dict, ecosystem: str, name: str) -> list[str]:
    out = []
    for aff in vuln.get("affected", []):
        pkg = aff.get("package", {})
        if pkg.get("name") != name or pkg.get("ecosystem") != ecosystem:
            continue
        for rng in aff.get("ranges", []):
            if rng.get("type") == "GIT":      # qui «fixed» e' un hash di commit, non una versione
                continue
            out += [e["fixed"] for e in rng.get("events", []) if "fixed" in e]
    return sorted(set(out))


# --- OSV --------------------------------------------------------------------
def osv_query(deps: list[tuple[str, str, str]]) -> dict[tuple[str, str, str], list[dict]]:
    """Per ogni (ecosistema, nome, versione) la lista di vulnerabilita' complete (con i dettagli)."""
    result: dict[tuple[str, str, str], list[dict]] = {}
    details: dict[str, dict] = {}
    for i in range(0, len(deps), 500):
        chunk = deps[i:i + 500]
        resp = _http(OSV_BATCH, {"queries": [{"package": {"name": n, "ecosystem": e}, "version": v}
                                             for e, n, v in chunk]})
        for dep, res in zip(chunk, resp.get("results", [])):
            vulns = []
            for v in res.get("vulns", []):
                if v["id"] not in details:
                    details[v["id"]] = _http(OSV_VULN.format(id=v["id"]))
                vulns.append(details[v["id"]])
            result[dep] = vulns
    return result


# --- KEV (in cache un giorno) -------------------------------------------------
def kev_set(cache_dir: Path, offline: bool = False, max_age_s: float = 86400) -> set[str]:
    cache_dir.mkdir(parents=True, exist_ok=True)
    p = cache_dir / "kev.json"
    fresh = p.exists() and time.time() - p.stat().st_mtime < max_age_s
    if not fresh and not offline:
        try:
            p.write_text(json.dumps(_http(KEV_URL, timeout=60)), encoding="utf-8")
        except ConnectionError:
            pass
    if p.exists():
        try:
            return {v["cveID"] for v in json.loads(p.read_text(encoding="utf-8")).get("vulnerabilities", [])}
        except (json.JSONDecodeError, KeyError):
            return set()
    return set()


# --- Exploit-DB (in cache una settimana) ---------------------------------------
def parse_exploitdb(csv_text: str) -> dict[str, list[int]]:
    """`files_exploits.csv` di Exploit-DB -> {CVE: [id degli exploit pubblici]}. La colonna `codes` elenca gli identificatori separati da «;»."""
    import csv
    import io
    out: dict[str, list[int]] = {}
    for row in csv.DictReader(io.StringIO(csv_text)):
        try:
            eid = int(row.get("id", ""))
        except ValueError:
            continue
        for code in str(row.get("codes", "")).split(";"):
            code = code.strip().upper()
            if code.startswith("CVE-") and eid not in out.setdefault(code, []):
                out[code].append(eid)
    return out


def exploitdb_map(cache_dir: Path, offline: bool = False, max_age_s: float = 7 * 86400) -> dict[str, list[int]]:
    cache_dir.mkdir(parents=True, exist_ok=True)
    p = cache_dir / "exploitdb.json"
    fresh = p.exists() and time.time() - p.stat().st_mtime < max_age_s
    if not fresh and not offline:
        try:
            req = urllib.request.Request(EXPLOITDB_URL, headers={"User-Agent": UA["User-Agent"]})
            with urllib.request.urlopen(req, timeout=90) as r:
                p.write_text(json.dumps(parse_exploitdb(r.read().decode("utf-8", errors="replace"))), encoding="utf-8")
        except (urllib.error.URLError, TimeoutError):
            pass
    if p.exists():
        try:
            return {k: list(v) for k, v in json.loads(p.read_text(encoding="utf-8")).items()}
        except (json.JSONDecodeError, AttributeError):
            return {}
    return {}


# --- EPSS ---------------------------------------------------------------------
def epss_scores(cves: list[str]) -> dict[str, float]:
    out: dict[str, float] = {}
    for i in range(0, len(cves), 80):
        try:
            data = _http(EPSS_URL.format(cves=",".join(cves[i:i + 80])))
        except ConnectionError:
            continue
        for row in data.get("data", []):
            out[row["cve"]] = float(row["epss"])
    return out
