"""Inventario delle librerie da manifest e lockfile: (ecosistema, nome, versione, origine)."""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path

try:
    import tomllib as _toml  # Python >= 3.11
except ModuleNotFoundError:  # pragma: no cover
    import tomli as _toml  # type: ignore

# Nomi degli ecosistemi come li vuole OSV.dev
PYPI, NPM, CRATES, MAVEN, NUGET, GO = "PyPI", "npm", "crates.io", "Maven", "NuGet", "Go"


@dataclass(frozen=True)
class Dependency:
    ecosystem: str
    name: str
    version: str
    file: str            # manifest/lockfile di origine (relativo al repo)
    direct: bool = True
    pinned: bool = True  # False = versione da un range, non da un lockfile

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.ecosystem, self.name, self.version)


def _norm_py(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _requirements(path: Path, rel: str) -> list[Dependency]:
    out = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.split("#", 1)[0].strip()
        m = re.match(r"^([A-Za-z0-9_.\-]+)(?:\[[^\]]*\])?\s*==\s*([A-Za-z0-9_.!+\-]+)", line)
        if m:
            out.append(Dependency(PYPI, _norm_py(m.group(1)), m.group(2), rel))
        elif re.match(r"^[A-Za-z0-9_.\-]+", line) and not line.startswith(("-", "git+", "http")):
            m2 = re.match(r"^([A-Za-z0-9_.\-]+)", line)
            out.append(Dependency(PYPI, _norm_py(m2.group(1)), "", rel, pinned=False))  # senza versione fissata
    return out


def _toml_packages(path: Path, rel: str, eco: str, skip_local: bool) -> list[Dependency]:
    data = _toml.loads(path.read_text(encoding="utf-8"))
    out = []
    for p in data.get("package", []):
        if skip_local and "source" not in p:
            continue  # crate/pacchetto locale del workspace
        name = _norm_py(p["name"]) if eco == PYPI else p["name"]
        out.append(Dependency(eco, name, p.get("version", ""), rel, direct=False))
    return out


def _package_lock(path: Path, rel: str) -> list[Dependency]:
    data = json.loads(path.read_text(encoding="utf-8"))
    out = []
    for key, p in (data.get("packages") or {}).items():
        if not key or "version" not in p:
            continue
        name = key.split("node_modules/")[-1]
        out.append(Dependency(NPM, name, p["version"], rel, direct=key.count("node_modules/") == 1))
    if not out:  # lockfile v1
        for name, p in (data.get("dependencies") or {}).items():
            out.append(Dependency(NPM, name, p.get("version", ""), rel))
    return out


# dichiarazioni xmlns (virgolette doppie o singole), per leggere i pom senza namespace
_XMLNS = re.compile(r"\sxmlns(?::\w+)?=(?:\"[^\"]*\"|'[^']*')")


def _pom(path: Path, rel: str) -> list[Dependency]:
    text = _XMLNS.sub("", path.read_text(encoding="utf-8", errors="replace"))
    root = ET.fromstring(text)
    props_el = root.find("properties")
    props = {el.tag: (el.text or "").strip() for el in (props_el if props_el is not None else [])}
    parent_ver = (root.findtext("parent/version") or "").strip()
    props.update({"project.version": (root.findtext("version") or parent_ver).strip()})
    out = []
    for d in root.iter("dependency"):
        g, a, v = (d.findtext(x) or "" for x in ("groupId", "artifactId", "version"))
        v = re.sub(r"\$\{([^}]+)\}", lambda m: props.get(m.group(1), m.group(0)), v.strip())
        if g and a:
            # senza versione = gestita da un BOM/parent (es. Spring Boot): non risolvibile qui
            out.append(Dependency(MAVEN, f"{g.strip()}:{a.strip()}", v if "${" not in v else "", rel,
                                  pinned=bool(v and "${" not in v)))
    return out


def _nuget_lock(path: Path, rel: str) -> list[Dependency]:
    data = json.loads(path.read_text(encoding="utf-8"))
    out = []
    for deps in (data.get("dependencies") or {}).values():
        for name, p in deps.items():
            out.append(Dependency(NUGET, name, p.get("resolved", ""), rel, direct=p.get("type") == "Direct"))
    return out


def _csproj(path: Path, rel: str) -> list[Dependency]:
    out = []
    for el in ET.fromstring(path.read_text(encoding="utf-8-sig")).iter("PackageReference"):
        name = el.get("Include") or ""
        ver = el.get("Version") or el.findtext("Version") or ""
        if name:
            out.append(Dependency(NUGET, name, ver, rel, pinned=bool(ver and not re.search(r"[\[\](),*]", ver))))
    return out


def _go_mod(path: Path, rel: str) -> list[Dependency]:
    out = []
    for m in re.finditer(r"^\s*(?:require\s+)?([\w.\-/]+\.[\w.\-/]+)\s+(v[\w.\-+]+)", path.read_text(encoding="utf-8"), re.M):
        out.append(Dependency(GO, m.group(1), m.group(2), rel))
    return out


_PARSERS = [
    ("requirements*.txt", lambda p, r: _requirements(p, r)),
    ("poetry.lock", lambda p, r: _toml_packages(p, r, PYPI, False)),
    ("uv.lock", lambda p, r: _toml_packages(p, r, PYPI, True)),
    ("Cargo.lock", lambda p, r: _toml_packages(p, r, CRATES, True)),
    ("package-lock.json", _package_lock),
    ("pom.xml", _pom),
    ("packages.lock.json", _nuget_lock),
    ("*.csproj", _csproj),
    ("go.mod", _go_mod),
]


def is_manifest(file: str) -> bool:
    """Un elenco di librerie: lo leggono i controlli delle librerie, che sanno versioni e vulnerabilità vere."""
    name = file.rsplit("/", 1)[-1]
    return any(fnmatch(name, pattern) for pattern, _ in _PARSERS)


def inventory(repo: Path, files: list[str] | None = None, exclude: tuple[str, ...] = ()) -> list[Dependency]:
    """Tutte le dipendenze del repo; `files` restringe a manifest/lockfile dati (es. quelli cambiati dal diff)."""
    seen: dict[tuple, Dependency] = {}
    for pattern, parser in _PARSERS:
        for p in sorted(repo.rglob(pattern)):
            rel = p.relative_to(repo).as_posix()
            if any(part in exclude for part in p.relative_to(repo).parts):
                continue
            if files is not None and rel not in files:
                continue
            try:
                for d in parser(p, rel):
                    seen.setdefault((d.ecosystem, d.name, d.version, d.file), d)
            except Exception:
                continue  # un manifest illeggibile non deve fermare il resto
    return list(seen.values())
