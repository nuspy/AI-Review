"""Riconoscimento automatico di linguaggi e framework dai file dello scope e dai file di build."""
from __future__ import annotations

from pathlib import Path

EXT = {
    ".py": "python", ".java": "java", ".kt": "kotlin", ".rs": "rust", ".cs": "csharp",
    ".js": "javascript", ".jsx": "javascript", ".ts": "typescript", ".tsx": "typescript",
    ".go": "go", ".php": "php", ".rb": "ruby", ".c": "c", ".cpp": "cpp", ".h": "c",
}

MARKERS = {
    "pom.xml": "java", "build.gradle": "java", "build.gradle.kts": "java",
    "pyproject.toml": "python", "requirements.txt": "python", "setup.py": "python",
    "Cargo.toml": "rust", "go.mod": "go", "package.json": "javascript", "composer.json": "php",
    "Gemfile": "ruby",
}


def languages(repo: Path, files: list[str]) -> set[str]:
    langs = {EXT[Path(f).suffix.lower()] for f in files if Path(f).suffix.lower() in EXT}
    for name, lang in MARKERS.items():
        if (repo / name).exists():
            langs.add(lang)
    if any(p.suffix in (".csproj", ".sln") for p in repo.glob("*")):
        langs.add("csharp")
    return langs


def frameworks(repo: Path) -> set[str]:
    found: set[str] = set()
    for pom in [repo / "pom.xml", repo / "build.gradle", repo / "build.gradle.kts"]:
        if pom.exists() and "spring" in pom.read_text(encoding="utf-8", errors="ignore").lower():
            found.add("spring")
    pkg = repo / "package.json"
    if pkg.exists():
        t = pkg.read_text(encoding="utf-8", errors="ignore").lower()
        for fw in ("react", "vue", "angular", "next", "express"):
            if f'"{fw}"' in t:
                found.add(fw)
    return found
