"""Le correzioni che superano le prove e non vanno scritte lo stesso. Si legge solo il codice: nessuna domanda al modello.

- Una funzione che nessuno chiama e che nessun'altra sostituisce non si toglie: spesso e' un lavoro finito che ha perso la chiamata.
- Una modifica che ha come unico motivo la semplicita' non crea una funzione con troppi valori da passare.
- I file scritti da altri e tenuti qui come sono (`paths.others`) non si riordinano: la prossima versione cancellerebbe il lavoro. Un errore vero si corregge."""
from __future__ import annotations

from fnmatch import fnmatch
from pathlib import Path

from . import languages, lostnames

NAME = "vale la pena"
TIDY = ("llm:simplicity", "llm:patterns", "patterns", "orphans")       # chi trova codice che si puo' scrivere meglio, non un errore


def only_tidies(members: list[dict]) -> bool:
    return bool(members) and all(str(f["source"]) in TIDY for f in members)


def of_others(rel: str, cfg: dict) -> bool:
    return any(fnmatch(rel, p) or rel.startswith(p.rstrip("/") + "/") for p in cfg.get("paths", {}).get("others") or [])


def unfit(cfg: dict, members: list[dict], was: dict[str, str | None], new: dict[str, str]) -> str:
    """Perche' la modifica non va scritta; vuoto se va bene."""
    for f in members:
        info = (f.get("extra") or {}).get("orphan") or {}
        if f["source"] == "orphans" and info.get("symbol") and not (info.get("answer") or {}).get("same_as"):
            name = str(info["symbol"]).split(".")[-1]
            if any((a := lostnames.names(rel, was.get(rel) or "")) and (b := lostnames.names(rel, text)) and name in a[0] - b[0] for rel, text in new.items()):
                return f"toglie «{info['symbol']}», e nessun'altra funzione fa lo stesso lavoro: va collegata dove quel lavoro serve, o la toglie la persona"
    if not only_tidies(members):
        return ""
    theirs = [rel for rel in new if of_others(rel, cfg)]
    if theirs:
        return f"riordina file scritti da altri: {', '.join(theirs[:3])}"
    most = int(cfg.get("fixes", {}).get("most_parameters", 7))
    for rel, text in new.items():
        lang, ext = languages.of(rel), Path(rel).suffix.lower()
        if lang and most:
            old = lang.functions(was.get(rel) or "", ext)
            for name, fn in lang.functions(text, ext).items():
                if name not in old and (fn.most or 0) > most:
                    return f"per semplificare crea «{name}», che chiede {fn.most} valori: si legge peggio di prima"
    return ""
