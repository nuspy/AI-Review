"""Rimozione dei segreti dal codice prima di mandarlo a un modello. Mantiene il numero di righe."""
from __future__ import annotations

import fnmatch
import functools
import re
from pathlib import PurePosixPath

MASK = "[RIMOSSO]"
MASK_NOTE = f"In the text below `{MASK}` stands for a value that was hidden before it was sent: the file holds the real value there. Never report it, and never write it in a change."

SENSITIVE_FILES = (".env", ".env.*", "*.pem", "*.key", "*.p12", "*.pfx", "id_rsa*", "id_ed25519*",
                   "credentials*", "secrets.*", "*.keystore", "*.jks", "*.kdbx")

_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S)
_ASSIGN = re.compile(
    r"""(?ix)((?:["']?[\w.\-]*(?:password|passwd|pwd|secret|token|api[_\-]?key|apikey|credential|auth(?!or))[\w.\-]*["']?)
        \s*[:=]\s*)(["'])([^"'\n]{4,})\2""")
_COUNT = re.compile(r"(?i)tokens[\"']?\s*[:=]\s*$")
_TOKENS = [
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{36,}"),
    re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{20,}"),
]


@functools.lru_cache(maxsize=100_000)
def is_sensitive_file(path: str) -> bool:
    name = PurePosixPath(path).name
    return any(fnmatch.fnmatch(name, pat) for pat in SENSITIVE_FILES)


def redact(text: str) -> tuple[str, int]:
    """(testo ripulito, numero di sostituzioni)."""
    n = 0

    def key(m: re.Match) -> str:
        nonlocal n
        n += 1
        return "[CHIAVE PRIVATA RIMOSSA]" + "\n" * m.group(0).count("\n")

    text = _PRIVATE_KEY.sub(key, text)

    def assign(m: re.Match) -> str:
        nonlocal n
        if _COUNT.search(m.group(1)) and m.group(3).isalpha():      # "max_tokens": "length" is a count of tokens, not a token
            return m.group(0)
        n += 1
        return f"{m.group(1)}{m.group(2)}{MASK}{m.group(2)}"

    text = _ASSIGN.sub(assign, text)
    for pat in _TOKENS:
        text, k = pat.subn(MASK, text)
        n += k
    return text, n
