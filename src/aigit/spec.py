"""`reviews.md`: le specifiche supplementari di review scritte dal team, in Markdown libero, nella radice del progetto."""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path

TEMPLATE = """# Specifiche di review del progetto

<!--
Scrivi qui, in linguaggio normale, cosa vuoi che aigit controlli IN PIU' rispetto alle regole predefinite.
Ogni punto elenco e' una richiesta. Usa titoli (## ...) per raggruppare i temi: aigit li divide in sessioni
di revisione separate, cosi' ogni controllo resta mirato e non si diluisce tra gli altri.
Se una richiesta deve bloccare il push, scrivilo («bloccante»). Se vale solo per certe cartelle, nominale.
Il file e' del progetto: si committa e lo vede tutto il team. Cambiarlo rifa da solo la divisione in sessioni.
-->

## Esempio (cancellalo)

<!--
- Ogni endpoint REST in `src/api/` deve validare l'input con un DTO e mai con i parametri grezzi (bloccante).
- Le query al database passano dal repository, mai dai controller.
- Niente `print` nel codice di produzione: si usa il logger del progetto.
-->
"""

_COMMENT = re.compile(r"<!--.*?-->", re.S)


def spec_path(repo: Path, cfg: dict) -> Path:
    return repo / cfg.get("spec", {}).get("path", "reviews.md")


def init(repo: Path, cfg: dict) -> tuple[Path, bool]:
    """Crea il file con il modello se manca (mai sovrascrive). Ritorna (percorso, creato)."""
    p = spec_path(repo, cfg)
    if p.exists():
        return p, False
    p.write_text(TEMPLATE, encoding="utf-8")
    return p, True


def has_content(text: str) -> bool:
    """True se c'e' qualcosa oltre a commenti, titoli e righe vuote."""
    body = _COMMENT.sub("", text)
    return any(l.strip() and not l.lstrip().startswith("#") for l in body.splitlines())


def read(repo: Path, cfg: dict) -> tuple[str, bool]:
    """(testo senza commenti HTML, troncato?). Stringa vuota se il file manca o non ha richieste."""
    p = spec_path(repo, cfg)
    if not p.is_file():
        return "", False
    raw = p.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
    if not has_content(raw):
        return "", False
    text = _COMMENT.sub("", raw).strip()
    limit = int(cfg.get("spec", {}).get("max_chars", 20000))
    return (text[:limit], True) if len(text) > limit else (text, False)


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def open_in_editor(path: Path) -> str:
    """Apre il file nel programma predefinito del sistema. Ritorna il nome del metodo usato."""
    if sys.platform == "win32":
        os.startfile(str(path))                         # noqa: S606 - percorso del progetto, scelto dall'utente
        return "startfile"
    cmd = "open" if sys.platform == "darwin" else "xdg-open"
    subprocess.Popen([cmd, str(path)])                  # noqa: S603
    return cmd
