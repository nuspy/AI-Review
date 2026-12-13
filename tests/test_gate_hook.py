import json
import subprocess
import sys
from pathlib import Path

import pytest

from aigit import config as cfgmod
from aigit import gitutil, hooks
from aigit.gate import is_blocking
from aigit.models import Finding, Severity

CFG = cfgmod.load(Path("."))


def _f(sev, **kw):
    f = Finding("bandit", "B1", "security", sev, "m", "a.py", 1, 1, **kw)
    f.compute_fingerprint("x")
    return f


def test_gate_thresholds_and_marks():
    assert is_blocking(_f(Severity.HIGH), CFG)
    assert not is_blocking(_f(Severity.MEDIUM), CFG)
    assert not is_blocking(_f(Severity.CRITICAL, on_changed_line=False), CFG)     # preesistente: passabile
    for st in ("false_positive", "accepted", "deferred"):
        assert not is_blocking(_f(Severity.CRITICAL, status=st), CFG)             # restano in lista, non bloccano


def test_kev_blocks_even_below_threshold():
    f = Finding("deps", "GHSA-x", "dependency", Severity.LOW, "m", "r.txt", extra={"kev": True})
    assert is_blocking(f, CFG)


@pytest.fixture
def repo(tmp_path):
    def sh(*a, cwd=None):
        subprocess.run(["git", *a], cwd=cwd or work, check=True, capture_output=True)
    work, bare = tmp_path / "work", tmp_path / "remote.git"
    work.mkdir()
    sh("init", "-q", "--bare", str(bare), cwd=tmp_path)
    sh("init", "-q", "-b", "main")
    sh("config", "user.email", "t@t")
    sh("config", "user.name", "t")
    (work / "a.py").write_text("import os\nx = 1\n")
    sh("add", "-A")
    sh("commit", "-qm", "one")
    sh("remote", "add", "origin", str(bare))
    return work, sh


def test_push_range_for_new_branch_includes_root_commit(repo):
    work, sh = repo
    head = gitutil.git(work, "rev-parse", "HEAD").strip()
    rng = gitutil.push_range(work, "origin", head, gitutil.ZERO)
    assert gitutil.changed_files(work, rng) == ["a.py"]
    assert gitutil.changed_lines(work, rng)["a.py"] == {1, 2}


def test_push_range_existing_branch_and_delete(repo):
    work, sh = repo
    sh("push", "-q", "origin", "main")
    first = gitutil.git(work, "rev-parse", "HEAD").strip()
    (work / "a.py").write_text("import os\nx = 1\ny = 2\n")
    sh("commit", "-qam", "two")
    head = gitutil.git(work, "rev-parse", "HEAD").strip()
    rng = gitutil.push_range(work, "origin", head, first)
    assert gitutil.changed_lines(work, rng)["a.py"] == {3}                       # solo la riga nuova
    assert gitutil.push_range(work, "origin", gitutil.ZERO, first) is None       # cancellazione: niente da analizzare


def test_hook_install_chains_and_restores_existing_hook(repo):
    work, _ = repo
    d = gitutil.hooks_dir(work)
    d.mkdir(parents=True, exist_ok=True)
    (d / "pre-push").write_text("#!/bin/sh\necho mio\n")
    hooks.install(work, "pre-push")
    assert (d / "pre-push.aigit-orig").exists() and hooks.status(work)["pre-push"]
    assert not hooks.status(work)["pre-commit"]                                  # pre-commit solo su richiesta
    assert hooks.uninstall(work, "pre-push")
    assert (d / "pre-push").read_text().startswith("#!/bin/sh\necho mio")        # hook di prima ripristinato


def test_skip_env_bypasses_hook(repo):
    work, _ = repo
    r = subprocess.run([sys.executable, "-m", "aigit", "hook", "pre-push", "origin"], cwd=work, input="",
                       capture_output=True, text=True, env={**__import__("os").environ, "AIGIT_SKIP": "1"})
    assert r.returncode == 0 and "AIGIT_SKIP" in r.stderr
