import json
import time

import pytest

from aigit import config as cfgmod
from aigit.deps import checker, inventory, sources
from aigit.deps.inventory import Dependency
from aigit.store import Store


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path)
    yield s
    s.close()


@pytest.fixture
def osv(monkeypatch):
    """OSV finto: conta le chiamate di rete e restituisce una vulnerabilita' per requests@2.19.0."""
    calls = []

    def fake(deps):
        calls.append(list(deps))
        vuln = {"id": "GHSA-x", "aliases": ["CVE-2018-18074"], "summary": "creds", "modified": "2026-01-01",
                "severity": [{"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:N/A:N"}],
                "affected": [{"package": {"name": "requests", "ecosystem": "PyPI"},
                              "ranges": [{"events": [{"introduced": "0"}, {"fixed": "2.20.0"}]}]}]}
        return {d: ([vuln] if d == ("PyPI", "requests", "2.19.0") else []) for d in deps}

    monkeypatch.setattr(sources, "osv_query", fake)
    monkeypatch.setattr(sources, "epss_scores", lambda cves: {c: 0.01 for c in cves})
    monkeypatch.setattr(sources, "kev_set", lambda *a, **k: set())
    return calls


def _cfg(**deps):
    cfg = cfgmod.load(__import__("pathlib").Path("."))
    cfg["deps"].update(deps)
    return cfg


def test_cvss3_known_vector():
    # AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:N/A:N = 7.5 (alta)
    assert sources.cvss3_score("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:N/A:N") == 7.5
    assert sources.cvss3_score("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H") == 10.0
    assert sources.cvss3_score("CVSS:4.0/AV:N") is None


def test_state_is_reused_and_recheck_forces_network(store, osv):
    deps = [Dependency("PyPI", "requests", "2.19.0", "requirements.txt")]
    r1 = checker.check_dependencies(store, deps, _cfg())
    assert len(osv) == 1 and not r1[0].from_cache and r1[0].status == "vulnerable"
    assert r1[0].vulns[0]["severity"] == 3 and r1[0].vulns[0]["fixed"] == ["2.20.0"]

    r2 = checker.check_dependencies(store, deps, _cfg())
    assert len(osv) == 1, "stato valido: nessuna nuova chiamata"
    assert r2[0].from_cache and r2[0].checked_at == r1[0].checked_at

    checker.check_dependencies(store, deps, _cfg(), recheck=True)
    assert len(osv) == 2, "il ricontrollo a richiesta ricontatta la rete"


def test_new_version_is_checked_alone_and_other_stay_cached(store, osv):
    a = Dependency("PyPI", "requests", "2.19.0", "requirements.txt")
    b = Dependency("PyPI", "requests", "2.32.0", "other/requirements.txt")   # versione diversa = voce distinta
    checker.check_dependencies(store, [a], _cfg())
    checker.check_dependencies(store, [a, b], _cfg())
    assert osv[1] == [b.key]


def test_ttl_expiry_and_offline_ignores_expiry(store, osv):
    d = [Dependency("PyPI", "requests", "2.19.0", "requirements.txt")]
    checker.check_dependencies(store, d, _cfg())
    store.db.execute("UPDATE dep_check SET checked_at=?", (time.time() - 40 * 86400,))
    store.db.commit()
    checker.check_dependencies(store, d, _cfg(mode="cache-only"))
    assert len(osv) == 1, "cache-only usa lo stato anche se scaduto"
    checker.check_dependencies(store, d, _cfg(ttl_days=14))
    assert len(osv) == 2, "scaduto: si riverifica"
    checker.check_dependencies(store, d, _cfg(ttl_days=0))
    assert len(osv) == 2, "ttl 0 = mai in automatico"


def test_network_failure_keeps_stale_state_and_never_crashes(store, osv, monkeypatch):
    d = [Dependency("PyPI", "requests", "2.19.0", "requirements.txt")]
    checker.check_dependencies(store, d, _cfg())

    def boom(_):
        raise ConnectionError("giu'")
    monkeypatch.setattr(sources, "osv_query", boom)
    r = checker.check_dependencies(store, d, _cfg(), recheck=True)
    assert r[0].status == "vulnerable" and r[0].note       # resta lo stato precedente, con la nota dell'errore


def test_unpinned_is_unverified_not_clean(store, osv):
    r = checker.check_dependencies(store, [Dependency("Maven", "g:a", "", "pom.xml", pinned=False)], _cfg())
    assert r[0].status == "unverified" and not osv


def test_kev_raises_to_critical(store, osv, monkeypatch):
    monkeypatch.setattr(sources, "kev_set", lambda *a, **k: {"CVE-2018-18074"})
    r = checker.check_dependencies(store, [Dependency("PyPI", "requests", "2.19.0", "r.txt")], _cfg())
    f = checker.to_findings(r)[0]
    assert r[0].kev and int(f.severity) == 4 and f.extra["kev"]


def test_inventory_parsers(tmp_path):
    (tmp_path / "requirements.txt").write_text("Requests==2.19.0  # x\nflask\n-r other.txt\n")
    (tmp_path / "package-lock.json").write_text(json.dumps(
        {"packages": {"": {}, "node_modules/lodash": {"version": "4.17.20"},
                      "node_modules/a/node_modules/b": {"version": "1.0.0"}}}))
    (tmp_path / "Cargo.lock").write_text('[[package]]\nname = "me"\nversion = "0.1.0"\n\n'
                                         '[[package]]\nname = "serde"\nversion = "1.0.0"\nsource = "registry+x"\n')
    (tmp_path / "pom.xml").write_text(
        "<project xmlns='http://maven.apache.org/POM/4.0.0'><properties><j>2.15.0</j></properties><dependencies>"
        "<dependency><groupId>com.fasterxml.jackson.core</groupId><artifactId>jackson-databind</artifactId>"
        "<version>${j}</version></dependency>"
        "<dependency><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-web</artifactId>"
        "</dependency></dependencies></project>")
    inv = {(d.ecosystem, d.name, d.version): d for d in inventory(tmp_path)}
    assert ("PyPI", "requests", "2.19.0") in inv
    assert ("PyPI", "flask", "") in inv and not inv[("PyPI", "flask", "")].pinned
    assert ("npm", "lodash", "4.17.20") in inv and ("npm", "b", "1.0.0") in inv
    assert ("crates.io", "serde", "1.0.0") in inv and not any(k[1] == "me" for k in inv)
    assert ("Maven", "com.fasterxml.jackson.core:jackson-databind", "2.15.0") in inv
    assert inv[("Maven", "org.springframework.boot:spring-boot-starter-web", "")].pinned is False


# ---- Exploit-DB: un exploit pubblico alza la gravita' di un livello; la fonte e' spenta di default
EDB_CSV = ("id,file,description,date_published,author,type,platform,port,date_added,date_updated,verified,codes,tags\n"
           "44449,exploits/x/44449.py,Requests creds leak,2018-08-01,a,remote,python,,2018-08-01,2018-08-01,1,CVE-2018-18074;OSVDB-1,\n"
           "50001,exploits/y/50001.txt,Altro,2020-01-01,b,local,linux,,2020-01-01,2020-01-01,0,CVE-2020-0001,\n"
           "xx,exploits/z/bad.txt,riga rotta,,,,,,,,,CVE-2021-1,\n"
           "50002,exploits/y/50002.txt,Senza CVE,2020-01-01,b,local,linux,,2020-01-01,2020-01-01,0,OSVDB-9,\n")


def test_exploitdb_csv_is_parsed_into_a_cve_map():
    m = sources.parse_exploitdb(EDB_CSV)
    assert m == {"CVE-2018-18074": [44449], "CVE-2020-0001": [50001]}


def test_exploitdb_is_off_by_default_and_raises_severity_when_on(store, osv, monkeypatch):
    monkeypatch.setattr(sources, "exploitdb_map", lambda *a, **k: {"CVE-2018-18074": [44449]})
    dep = [Dependency("PyPI", "requests", "2.19.0", "r.txt")]
    off = checker.check_dependencies(store, dep, _cfg())
    assert off[0].vulns[0]["exploit"] == [] and "exploitdb" not in cfgmod.load(__import__("pathlib").Path("."))["deps"]["sources"]
    base = int(off[0].vulns[0]["effective"])
    on = checker.check_dependencies(store, dep, _cfg(sources=["osv", "kev", "epss", "exploitdb"]))
    f = checker.to_findings(on)[0]
    assert on[0].vulns[0]["exploit"] == [44449] and int(on[0].vulns[0]["effective"]) == min(base + 1, 4)
    assert f.extra["exploit"] == [44449] and "Exploit-DB 44449" in f.message


def test_exploitdb_download_is_cached_and_offline_uses_only_the_cache(tmp_path, monkeypatch):
    import io
    calls = []

    class R(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_open(req, timeout=0):
        calls.append(req.full_url)
        return R(EDB_CSV.encode())

    monkeypatch.setattr(sources.urllib.request, "urlopen", fake_open)
    assert sources.exploitdb_map(tmp_path / "c", offline=True) == {} and calls == []                  # offline: nessuna rete
    assert sources.exploitdb_map(tmp_path / "c")["CVE-2018-18074"] == [44449] and len(calls) == 1
    sources.exploitdb_map(tmp_path / "c")
    assert len(calls) == 1                                                                           # in cache per una settimana
    assert sources.exploitdb_map(tmp_path / "c", offline=True)["CVE-2020-0001"] == [50001]
