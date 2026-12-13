"""Analizzatore Rust: `cargo clippy` (include rustc). Lavora per crate/workspace (cartella con Cargo.toml)."""
from __future__ import annotations

import json

from ..models import Finding, Severity
from .base import Analyzer, Skipped, run
from .projects import only_scope, rel, roots

# lint di correttezza/sicurezza di clippy che meritano piu' della gravita' minima
_CLIPPY_MEDIUM = {"eq_op", "absurd_extreme_comparisons", "never_loop", "out_of_bounds_indexing", "uninit_assumed_init",
                  "mem_replace_with_uninit", "invalid_regex", "ifs_same_cond", "match_same_arms", "missing_safety_doc",
                  "not_unsafe_ptr_arg_deref", "transmute_ptr_to_ref", "cast_ptr_alignment", "mut_from_ref", "suspicious_else_formatting",
                  "unit_cmp", "while_immutable_condition", "derive_hash_xor_eq", "iter_next_loop", "zst_offset"}


def parse_clippy(stdout: str, base, repo) -> list[Finding]:
    """`cargo clippy --message-format=json`: una riga JSON per messaggio; contano quelli con `reason: compiler-message`."""
    out: list[Finding] = []
    for line in stdout.splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if d.get("reason") != "compiler-message":
            continue
        m = d.get("message") or {}
        level = m.get("level")
        if level not in ("warning", "error"):
            continue
        spans = [s for s in m.get("spans", []) if s.get("is_primary")]
        if not spans:
            continue
        sp = spans[0]
        f = rel(sp.get("file_name", ""), base, repo)
        if not f:
            continue
        code = (m.get("code") or {}).get("code") or ("rustc-error" if level == "error" else "rustc")
        short = code.split("::")[-1]
        if level == "error":
            sev, cat = Severity.HIGH, "bug"
        elif short in _CLIPPY_MEDIUM:
            sev, cat = Severity.MEDIUM, "bug"
        else:
            sev, cat = Severity.LOW, "lint"
        out.append(Finding("clippy", code, cat, sev, m.get("message", ""), f, int(sp.get("line_start", 0)),
                           int(sp.get("line_end", sp.get("line_start", 0))), evidence=(m.get("rendered") or "")[:400]))
    return out


class Clippy(Analyzer):
    name = "clippy"
    languages = {"rust"}
    tool = "cargo"
    install_hint = "installa Rust (https://rustup.rs) e `rustup component add clippy`"

    def run(self, cmd, scope):
        probe = run([*cmd, "clippy", "--version"], scope.repo, timeout=60)
        if probe.returncode != 0:
            raise Skipped("clippy non installato: rustup component add clippy")
        out: list[Finding] = []
        for base in roots(scope, (".rs",), ("Cargo.toml",)):
            r = run([*cmd, "clippy", "--message-format=json", "--quiet", *self.options.get("args", [])], base,
                    timeout=int(self.options.get("timeout_s", 900)))
            out += parse_clippy(r.stdout, base, scope.repo)
        return only_scope(out, scope)
