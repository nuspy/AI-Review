"""Diff in stile GitHub: righe verdi (aggiunte) e rosse (tolte) con colore leggero, numeri di riga vecchi e nuovi,
simboli + e -, intestazioni `@@ -a,b +c,d @@`, evidenza delle parole cambiate dentro una riga.

Una sola rappresentazione serve tre usi: il blocco ```diff del documento Markdown (GitHub lo colora da solo), l'HTML
dell'export e i dati JSON della GUI. Il testo di partenza e' sempre un unified diff.
"""
from __future__ import annotations

import difflib
import html
import re
from dataclasses import dataclass, field
from pathlib import Path

STATIC = Path(__file__).resolve().parent / "gui" / "static"
_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$")
_TOKEN = re.compile(r"\w+|\s+|[^\w\s]")


@dataclass
class Line:
    kind: str                         # ctx | add | del
    old_no: int | None
    new_no: int | None
    text: str
    marks: list[tuple[int, int]] = field(default_factory=list)      # intervalli di caratteri cambiati (parole)


@dataclass
class Hunk:
    old_start: int
    old_len: int
    new_start: int
    new_len: int
    hint: str = ""
    lines: list[Line] = field(default_factory=list)

    @property
    def header(self) -> str:
        a = f"{self.old_start},{self.old_len}" if self.old_len != 1 else f"{self.old_start}"
        b = f"{self.new_start},{self.new_len}" if self.new_len != 1 else f"{self.new_start}"
        return f"@@ -{a} +{b} @@{self.hint}"


@dataclass
class FileDiff:
    path: str
    status: str = "modified"          # modified | new | deleted
    hunks: list[Hunk] = field(default_factory=list)

    @property
    def added(self) -> int:
        return sum(1 for h in self.hunks for l in h.lines if l.kind == "add")

    @property
    def removed(self) -> int:
        return sum(1 for h in self.hunks for l in h.lines if l.kind == "del")


# ---------------------------------------------------------------------------- costruzione
def unified(path: str, old: str | None, new: str | None, context: int = 3) -> str:
    """Unified diff di un file; `old`/`new` None = file inesistente (creato / cancellato)."""
    a = [] if old is None else old.splitlines(keepends=True)
    b = [] if new is None else new.splitlines(keepends=True)
    lines = list(difflib.unified_diff(a, b, "/dev/null" if old is None else f"a/{path}",
                                      "/dev/null" if new is None else f"b/{path}", n=context))
    out = []
    for l in lines:                    # una riga senza fine riga finale: come fa git
        out.append(l if l.endswith("\n") else l + "\n\\ No newline at end of file\n")
    return "".join(out)


def _word_marks(old: str, new: str) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    a, b = _TOKEN.findall(old), _TOKEN.findall(new)
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    words = difflib.SequenceMatcher(None, [x for x in a if not x.isspace()], [x for x in b if not x.isspace()], autojunk=False)
    if words.ratio() < 0.4:                                       # righe quasi diverse: evidenziarle tutte non dice nulla
        return [], []
    ma, mb = [], []
    pa = pb = 0
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        la, lb = sum(map(len, a[i1:i2])), sum(map(len, b[j1:j2]))
        if tag != "equal":
            if la:
                ma.append((pa, pa + la))
            if lb:
                mb.append((pb, pb + lb))
        pa, pb = pa + la, pb + lb
    return ma, mb


def _mark_pairs(h: Hunk) -> None:
    """Dentro un blocco di righe tolte seguito da righe aggiunte, accoppia le righe e segna le parole cambiate."""
    i, ls = 0, h.lines
    while i < len(ls):
        if ls[i].kind != "del":
            i += 1
            continue
        j = i
        while j < len(ls) and ls[j].kind == "del":
            j += 1
        k = j
        while k < len(ls) and ls[k].kind == "add":
            k += 1
        for d, a in zip(ls[i:j], ls[j:k]):
            d.marks, a.marks = _word_marks(d.text, a.text)
        i = k


def parse_unified(text: str) -> list[FileDiff]:
    """Legge uno o piu' file da un unified diff (quello di git o di difflib)."""
    files: list[FileDiff] = []
    cur: FileDiff | None = None
    hunk: Hunk | None = None
    old_no = new_no = old_left = new_left = 0
    old_name = ""
    for raw in text.splitlines():
        if raw.startswith("--- ") and old_left <= 0 and new_left <= 0:      # fuori da un blocco: nuova intestazione di file
            old_name, cur, hunk = raw[4:].strip(), None, None
            continue
        if raw.startswith("+++ ") and cur is None:
            new_name = raw[4:].strip()
            path = (new_name if new_name != "/dev/null" else old_name)
            path = re.sub(r"^[ab]/", "", path)
            cur = FileDiff(path, "new" if old_name == "/dev/null" else "deleted" if new_name == "/dev/null" else "modified")
            files.append(cur)
            continue
        m = _HUNK.match(raw)
        if m and cur is not None:
            a, b, c, d, hint = m.groups()
            hunk = Hunk(int(a), int(b) if b is not None else 1, int(c), int(d) if d is not None else 1, hint)
            cur.hunks.append(hunk)
            old_no, new_no, old_left, new_left = hunk.old_start, hunk.new_start, hunk.old_len, hunk.new_len
            continue
        if hunk is None or raw.startswith("\\"):
            continue
        if raw.startswith("+"):
            hunk.lines.append(Line("add", None, new_no, raw[1:]))
            new_no, new_left = new_no + 1, new_left - 1
        elif raw.startswith("-"):
            hunk.lines.append(Line("del", old_no, None, raw[1:]))
            old_no, old_left = old_no + 1, old_left - 1
        else:
            hunk.lines.append(Line("ctx", old_no, new_no, raw[1:] if raw.startswith(" ") else raw))
            old_no, new_no, old_left, new_left = old_no + 1, new_no + 1, old_left - 1, new_left - 1
    for f in files:
        for h in f.hunks:
            _mark_pairs(h)
    return files


# ---------------------------------------------------------------------------- uscite
def to_dict(fd: FileDiff) -> dict:
    return {"path": fd.path, "status": fd.status, "added": fd.added, "removed": fd.removed,
            "hunks": [{"header": h.header, "old_start": h.old_start, "new_start": h.new_start,
                       "lines": [{"kind": l.kind, "old": l.old_no, "new": l.new_no, "text": l.text, "marks": l.marks}
                                 for l in h.lines]} for h in fd.hunks]}


def _code_html(l: Line) -> str:
    if not l.marks:
        return html.escape(l.text) or "&nbsp;"
    out, pos = [], 0
    for a, b in sorted(l.marks):
        out.append(html.escape(l.text[pos:a]))
        out.append(f"<mark>{html.escape(l.text[a:b])}</mark>")
        pos = b
    out.append(html.escape(l.text[pos:]))
    return "".join(out)


_SIGN = {"add": "+", "del": "-", "ctx": " "}
_WORD = {"add": "riga aggiunta", "del": "riga tolta", "ctx": "riga invariata"}


def render_html(fd: FileDiff) -> str:
    """Tabella del diff per un file (HTML statico; gli stili sono in `css()`)."""
    label = {"new": "nuovo file", "deleted": "file cancellato"}.get(fd.status, "")
    rows = []
    for h in fd.hunks:
        rows.append(f'<tr class="aig-hunk"><td class="aig-no"></td><td class="aig-no"></td><td class="aig-sign"></td>'
                    f'<td class="aig-code">{html.escape(h.header)}</td></tr>')
        for l in h.lines:
            rows.append(
                f'<tr class="aig-{l.kind}"><td class="aig-no">{l.old_no or ""}</td><td class="aig-no">{l.new_no or ""}</td>'
                f'<td class="aig-sign" aria-label="{_WORD[l.kind]}">{_SIGN[l.kind]}</td>'
                f'<td class="aig-code">{_code_html(l)}</td></tr>')
    return (f'<div class="aig-file"><div class="aig-file-head"><span class="aig-path">{html.escape(fd.path)}</span>'
            f'{f"<span class=aig-tag>{label}</span>" if label else ""}'
            f'<span class="aig-stat"><b class="aig-plus">+{fd.added}</b> <b class="aig-minus">&minus;{fd.removed}</b></span></div>'
            f'<div class="aig-scroll"><table class="aig-diff">{"".join(rows)}</table></div></div>')


def css() -> str:
    return (STATIC / "diff.css").read_text(encoding="utf-8")


def render_block(text: str) -> str:
    """Un blocco ```diff del documento -> HTML ricco; se non e' un unified diff valido, resta testo."""
    files = parse_unified(text)
    if not files or not any(f.hunks for f in files):
        return f"<pre><code>{html.escape(text)}</code></pre>"
    return "".join(render_html(f) for f in files)
