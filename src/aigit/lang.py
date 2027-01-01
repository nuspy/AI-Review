"""La lingua di aigit. I testi nel codice sono in italiano; `lang/en.json` dice ognuno in inglese, con {0}, {1}… dove entrano nomi e numeri.

Si traduce dove il testo esce (comandi, risposte alla pagina, strumenti MCP, documenti), mai dove nasce: cosi' il programma confronta sempre gli stessi testi.
Il modello risponde nella lingua scelta."""
from __future__ import annotations

import builtins
import functools
import json
import locale
import os
import re
import time
from pathlib import Path

LANGS = {"it": "Italiano", "en": "English"}
FOLDER = Path(__file__).parent / "lang"
RAW = {"file", "path", "code", "diff", "patch", "content", "evidence", "symbol", "fingerprint", "rule_id", "source", "text", "old", "new", "url", "id", "branch", "scope", "fp", "sha", "config", "yaml", "base_url",
       "model", "name_raw", "category", "verdict", "status", "state", "kind", "event", "severity", "severity_label", "lens", "lang", "line", "files"}      # codice, nomi e parole che il programma confronta
_SLOT = re.compile(r"\{\d+\}")
_now = {"lang": "", "read": 0.0}


def _place() -> Path:
    home = os.environ.get("AIGIT_HOME") or Path.home() / ".aigit"
    return Path(home) / "language"


def current() -> str:
    """La lingua: AIGIT_LANG, poi quella scelta con `aigit lang` o nella pagina, poi quella del computer. Chi resta acceso si accorge del cambio."""
    if not _now["lang"] or time.monotonic() - _now["read"] > 2:
        said = os.environ.get("AIGIT_LANG", "")
        try:
            said = said or _place().read_text(encoding="utf-8").strip()
        except OSError:
            pass
        if said not in LANGS:
            said = "it" if (locale.getdefaultlocale()[0] or "").lower().startswith(("it", "italian")) else "en"
        _now.update(lang=said, read=time.monotonic())
    return _now["lang"]


def choose(lang: str) -> str:
    if lang not in LANGS:
        raise ValueError(f"lingua non conosciuta: {lang} (ci sono {', '.join(LANGS)})")
    p = _place()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(lang, encoding="utf-8")
    _now.update(lang=lang, read=time.monotonic())
    return lang


@functools.lru_cache(maxsize=4)
def catalogue(lang: str) -> dict[str, str]:
    p = FOLDER / f"{lang}.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}


@functools.lru_cache(maxsize=4)
def _patterns(lang: str) -> list[tuple[re.Pattern, str, str, bool]]:
    """I testi con dei posti vuoti, dal piu' preciso: (espressione, pezzo fisso da cercare prima, traduzione, poche parole fisse)."""
    out = []
    for it, other in catalogue(lang).items():
        fixed = _SLOT.split(it)
        if len(fixed) > 1 and max(map(len, fixed)) >= 3:
            order = _SLOT.findall(it)
            rx, seen = re.escape(fixed[0]), set()
            for slot, rest in zip(order, fixed[1:], strict=True):
                n = slot[1:-1]
                rx += (f"(?P=s{n})" if n in seen else f"(?P<s{n}>.*?)") + re.escape(rest)
                seen.add(n)
            words = sum(c.isalpha() for c in "".join(fixed))
            if words:
                out.append((sum(map(len, fixed)), re.compile(rx, re.S), max(fixed, key=len).strip(), other, words < 12))
    out.sort(key=lambda x: -x[0])
    return [x[1:] for x in out]


_CUTS = ("\n", "; ", " · ", " — ", ". ", ": ", ", ", " «")


def tr(text: str) -> str:
    """Il testo nella lingua scelta; cio' che non conosce resta com'e'."""
    lang = current()
    return text if lang == "it" or not text else _kept(text, lang)


@functools.lru_cache(maxsize=20000)
def _kept(text: str, lang: str) -> str:
    return _tr(text, lang, 0)


def _tr(text: str, lang: str, deep: int) -> str:
    bare = text.strip()
    if len(bare) < 2 or not any(c.isalpha() for c in bare):
        return text
    known = catalogue(lang)
    a = text.index(bare)
    around = (text[:a], text[a + len(bare):])
    if text in known:
        return known[text]
    if bare in known:
        return known[bare].join(around)
    if deep > 6:
        return text
    if "\n" not in bare:
        for rx, key, other, short in _patterns(lang):
            if key in bare and (m := rx.fullmatch(bare)) and not (short and len(bare) > 90):
                return _SLOT.sub(lambda s, m=m: _tr(m[f"s{s[0][1:-1]}"], lang, deep + 1), other).join(around)
    for cut in _CUTS:
        if cut in text:
            parts = [_tr(x, lang, deep + 1) for x in text.split(cut)]
            if cut in (", ", ". ") and any(p == x and " " in x.strip() for p, x in zip(parts, text.split(cut), strict=True)):
                break                                                  # una frase scritta da altri: non si traduce a meta'
            return cut.join(parts)
    m = re.match(r"^([#>*\-\s|✔✘?•]+|[\d.,]+\s+)(.+)$", text, re.S)           # i segni di un elenco o di una tabella, un numero davanti
    return m[1] + _tr(m[2], lang, deep + 1) if m else text


def tree(obj, key: str = ""):
    """Una risposta intera: si traducono i testi, non il codice ne' i nomi."""
    if current() == "it":
        return obj
    if isinstance(obj, str):
        return obj if key in RAW else tr(obj)
    if isinstance(obj, dict):
        return {k: v if k in RAW and isinstance(v, str) else tree(v, k) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [tree(x, key) for x in obj]
    return obj


def print(*a, **kw):  # noqa: A001  i moduli dei comandi lo usano al posto di quello di Python
    builtins.print(*(tr(x) if isinstance(x, str) and not x.lstrip().startswith(("{", "[")) else x for x in a), **kw)


def parser(p):
    """Gli aiuti di un comando e dei suoi sotto-comandi."""
    if current() == "it":
        return p
    p.description, p.epilog = tr(p.description or ""), tr(p.epilog or "")
    for act in p._actions:
        if act.help and act.help != "==SUPPRESS==":
            act.help = tr(act.help)
        if isinstance(act.metavar, str):
            act.metavar = tr(act.metavar)
        if isinstance(act.choices, dict):
            for sub in getattr(act, "_choices_actions", []):
                sub.help = tr(sub.help or "")
            for child in dict.fromkeys(act.choices.values()):
                parser(child)
    return p


def document(md: str) -> str:
    """Un documento Markdown: si traduce riga per riga, tranne dentro i blocchi di codice."""
    if current() == "it":
        return md
    out, inside = [], False
    for line in md.split("\n"):
        if line.lstrip().startswith("```"):
            inside = not inside
        out.append(line if inside or line.lstrip().startswith("```") else tr(line))
    return "\n".join(out)


def asked_of_model(system: str) -> str:
    """Le istruzioni del modello chiedono testi in italiano: nell'altra lingua se e' quella scelta."""
    return system if current() == "it" else re.sub(r"\bItalian\b", LANGS[current()], system)
