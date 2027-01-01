"""Le differenze fra i linguaggi, una voce ciascuno. Le regole dei controlli non stanno qui."""
from __future__ import annotations

import json
import os
import re
import subprocess
from functools import lru_cache
from pathlib import Path

from .base import Language

_JS_WORDS = frozenset("append appendChild before after catch click close closest every filter find finally flat focus forEach includes map match matches push reduce remove replace replaceAll "
                      "replaceChildren slice some splice test then toString trim join split indexOf concat keys values entries get set has add delete sort reverse pop shift startsWith endsWith padStart".split())
_WEB_SYSTEM = ("Math", "JSON", "Object", "Array", "Number", "String", "Date", "Intl", "Promise", "Reflect", "Symbol", "URL", "Blob", "window", "document", "navigator", "localStorage", "sessionStorage", "history",
               "location", "performance", "crypto", "fetch", "structuredClone", "queueMicrotask", "requestAnimationFrame", "process", "Buffer", "console", "globalThis")
_C_SYSTEM = ("std", "malloc", "calloc", "realloc", "free", "memcpy", "memmove", "memset", "memcmp", "strcpy", "strncpy", "strlen", "strcmp", "strtol", "strtoul", "atoi", "snprintf", "sprintf", "sscanf", "fopen", "fread", "fwrite",
             "fseek", "ftell", "fclose", "getenv", "qsort", "abort", "exit")


# ------------------------------------------------------------------ dove stanno i sorgenti delle librerie
def _node_modules(repo: Path, where: str) -> list[Path]:
    name = "/".join(where.split("/")[:2 if where.startswith("@") else 1]).removeprefix("node:")
    return [p for p in (repo / "node_modules" / name,) if p.is_dir()]


@lru_cache(maxsize=8)
def _go_home() -> tuple[Path, Path]:
    try:
        out = subprocess.run(["go", "env", "-json", "GOMODCACHE", "GOROOT"], capture_output=True, text=True, timeout=30)
        d = json.loads(out.stdout or "{}")
    except (OSError, ValueError, subprocess.SubprocessError):
        d = {}
    return Path(d.get("GOMODCACHE") or Path.home() / "go" / "pkg" / "mod"), Path(d.get("GOROOT") or "/usr/local/go")


def _go_library(repo: Path, where: str) -> list[Path]:
    cache, root = _go_home()
    if (repo / "vendor" / where).is_dir():
        return [repo / "vendor" / where]
    if "." not in where.split("/")[0]:
        return [p for p in (root / "src" / where,) if p.is_dir()]
    try:
        needed = dict(re.findall(r"^\s*(?:require\s+)?([\w./~-]+\.[\w./~-]+)\s+(v[\w.+-]+)", (repo / "go.mod").read_text(encoding="utf-8", errors="replace"), re.M))
    except OSError:
        return []
    for mod, version in sorted(needed.items(), key=lambda x: -len(x[0])):
        if where == mod or where.startswith(mod + "/"):
            at = cache / (re.sub(r"[A-Z]", lambda m: "!" + m.group(0).lower(), mod) + "@" + version) / where[len(mod):].strip("/")
            return [at] if at.is_dir() else []
    return []


def _rust_library(repo: Path, where: str) -> list[Path]:
    crate = re.sub(r"^(pub\s+)?use\s+", "", where).split("::")[0].strip().replace("_", "[_-]")
    home = Path(os.environ.get("CARGO_HOME") or Path.home() / ".cargo")
    lock = repo / "Cargo.lock"
    if not crate or not lock.is_file():
        return []
    got = re.search(rf'name = "({crate})"\s+version = "([^"]+)"', lock.read_text(encoding="utf-8", errors="replace"))
    return [p for p in (home / "registry" / "src").glob(f"*/{got.group(1)}-{got.group(2)}") if p.is_dir()] if got else []


def _composer(repo: Path, where: str) -> list[Path]:
    """Il pacchetto di vendor/ che dichiara il namespace importato (psr-4)."""
    space = re.sub(r"^use\s+(function\s+|const\s+)?|;$", "", where).strip("\\ ")
    try:
        installed = json.loads((repo / "vendor" / "composer" / "installed.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    rows = installed.get("packages", []) if isinstance(installed, dict) else installed
    return [repo / "vendor" / p["name"] for p in rows if any(ns and space.startswith(ns.strip("\\")) for ns in (p.get("autoload") or {}).get("psr-4", {}))][:2]


@lru_cache(maxsize=4)
def _gem_homes() -> tuple[Path, ...]:
    try:
        out = subprocess.run(["gem", "environment", "gempath"], capture_output=True, text=True, timeout=30, shell=os.name == "nt").stdout
    except (OSError, subprocess.SubprocessError):
        return ()
    return tuple(Path(x) / "gems" for x in out.strip().split(os.pathsep) if x)


def _gem(repo: Path, where: str) -> list[Path]:
    name = where.split("/")[0]
    return [p for h in (repo / "vendor" / "bundle", *_gem_homes()) if h.is_dir() for p in sorted(h.glob(f"**/gems/{name}-[0-9]*" if h.name == "bundle" else f"{name}-[0-9]*"), reverse=True)][:1]


def _c_headers(repo: Path, where: str) -> list[Path]:
    return [p.parent for base in ("include", "third_party", "external", "vendor", "deps") for p in ((repo / base / where),) if p.is_file()]


# ------------------------------------------------------------------ i linguaggi
_JS = {"function_declaration", "class_declaration", "method_definition"}
_JS_FN = {"function_declaration", "method_definition", "generator_function_declaration", "variable_declarator"}
_web = {"family": "web", "counts": False, "import_nodes": ("import_statement",), "own_words": _JS_WORDS, "system": _WEB_SYSTEM, "libraries": _node_modules, "late_imports": False,
        "call_nodes": {"call_expression": ("function",), "new_expression": ("constructor",)}, "loops": ("for_statement", "while_statement", "do_statement", "for_in_statement"),
        "test_file": r"(^|/)__tests__/|[._](test|spec)\.[cm]?[jt]sx?$|(^|/)tests?/.*\.[cm]?[jt]sx?$", "imports_as": r"(from|require\(|import\() *[\"'][^\"']*\b{name}(\.[cm]?[jt]sx?)?[\"']"}
_c = {"family": "c", "import_nodes": ("preproc_include",), "late_imports": True, "fixed_ok": True, "system": _C_SYSTEM, "libraries": _c_headers, "loops": ("for_statement", "while_statement", "do_statement", "for_range_loop"),
      "call_nodes": {"call_expression": ("function",)}, "test_file": r"(^|/)tests?/|(^|/)test_[^/]*\.\w+$|[._-]tests?\.\w+$", "imports_as": r"#include *[\"<][^\">]*\b{name}\.h", "own_words": frozenset("size begin end push_back emplace_back empty clear data find at insert erase c_str str first second get reset".split())}

LANGUAGES = (
    Language("javascript", (".js", ".jsx", ".mjs", ".cjs"), ("tree_sitter_javascript", "language"), _JS, _JS_FN, runner="javascript", **_web),
    Language("typescript", (".ts", ".tsx", ".mts", ".cts"), ("tree_sitter_typescript", "language_typescript"), {*_JS, "interface_declaration"}, _JS_FN, grammar_of={".tsx": "language_tsx"}, runner="typescript",
             **{**_web, "counts": True}),
    Language("java", (".java",), ("tree_sitter_java", "language"), {"class_declaration", "interface_declaration", "enum_declaration", "record_declaration", "method_declaration", "constructor_declaration"},
             {"method_declaration", "constructor_declaration"}, family="jvm", import_nodes=("import_declaration",), open_house=True, call_nodes={"method_invocation": ("object", "name"), "object_creation_expression": ("type",)},
             loops=("for_statement", "enhanced_for_statement", "while_statement", "do_statement"), system=("System", "Math", "String", "Integer", "Long", "Double", "Thread", "Runtime", "Objects", "Character"),
             test_file=r"(^|/)src/test/|(Test|Tests|IT)\.java$", imports_as=r"\b{name}\b", runner="java"),
    Language("kotlin", (".kt", ".kts"), ("tree_sitter_kotlin", "language"), {"class_declaration", "object_declaration", "function_declaration"}, {"function_declaration"}, family="jvm", import_nodes=("import",), open_house=True,
             call_nodes={"call_expression": ()}, return_nodes=("return_expression",), raise_nodes=("throw_expression",), loops=("for_statement", "while_statement", "do_while_statement"),
             system=("System", "Math", "println", "require", "check"), test_file=r"(^|/)src/test/|Tests?\.kt$", imports_as=r"\b{name}\b", runner="kotlin"),
    Language("rust", (".rs",), ("tree_sitter_rust", "language"), {"function_item", "impl_item", "struct_item", "trait_item", "enum_item"}, {"function_item"}, import_nodes=("use_declaration",), late_imports=True,
             call_nodes={"call_expression": ("function",)}, return_nodes=("return_expression",), raise_nodes=(), loops=("loop_expression", "for_expression", "while_expression"), system=("std", "core", "alloc"),
             test_file=r"(^|/)tests/[^/]+\.rs$", imports_as=r"\b{name}::", libraries=_rust_library, runner="rust"),
    Language("csharp", (".cs",), ("tree_sitter_c_sharp", "language"), {"class_declaration", "interface_declaration", "struct_declaration", "record_declaration", "method_declaration", "constructor_declaration", "local_function_statement"},
             {"method_declaration", "constructor_declaration", "local_function_statement"}, import_nodes=("using_directive",), open_house=True, call_nodes={"invocation_expression": ("function",), "object_creation_expression": ("type",)},
             raise_nodes=("throw_statement", "throw_expression"), loops=("for_statement", "foreach_statement", "while_statement", "do_statement"),
             system=("System", "Math", "File", "Path", "Directory", "Process", "Environment", "Console", "Task", "Thread", "Convert", "Encoding", "Regex", "Registry", "Marshal", "Interlocked", "GC", "JsonSerializer", "Application",
                     "MessageBox"), test_file=r"(Test|Tests)\.cs$|\.Tests?/", imports_as=r"\b{name}\b", runner="csharp"),
    Language("go", (".go",), ("tree_sitter_go", "language"), {"function_declaration", "method_declaration", "type_declaration"}, {"function_declaration", "method_declaration"}, import_nodes=("import_declaration",), open_house=True,
             call_nodes={"call_expression": ("function",)}, raise_nodes=(), loops=("for_statement",), test_file=r"_test\.go$", imports_as=r"\b{name}\b", libraries=_go_library, runner="go"),
    Language("php", (".php",), ("tree_sitter_php", "language_php"), {"function_definition", "class_declaration", "interface_declaration", "trait_declaration", "method_declaration"}, {"function_definition", "method_declaration"},
             import_nodes=("namespace_use_declaration",), call_nodes={"function_call_expression": ("function",), "member_call_expression": ("object", "name"), "scoped_call_expression": ("scope", "name"), "object_creation_expression": ()},
             raise_nodes=("throw_expression", "throw_statement"), loops=("for_statement", "foreach_statement", "while_statement", "do_statement"),
             system=("array_map", "array_filter", "json_encode", "json_decode", "file_get_contents", "file_put_contents", "fopen", "preg_match", "preg_replace", "str_replace", "strlen", "substr", "explode", "implode", "date", "strtotime",
                     "password_hash", "curl_init", "unlink", "rename", "mail", "header"), test_file=r"(^|/)tests?/|Test\.php$", imports_as=r"\b{name}\b", libraries=_composer, runner="php"),
    Language("ruby", (".rb",), ("tree_sitter_ruby", "language"), {"class", "module", "method", "singleton_method"}, {"method", "singleton_method"}, call_nodes={"call": ("receiver", "method")}, late_imports=True,
             return_nodes=("return",), raise_nodes=(), yield_nodes=("yield",), loops=("for", "while", "until"), system=("File", "Dir", "IO", "Time", "Process", "Kernel", "Math", "JSON", "ENV", "FileUtils", "Regexp"),
             test_file=r"(^|/)(spec|test)/|_(spec|test)\.rb$", imports_as=r"\b{name}\b", libraries=_gem, runner="ruby"),
    Language("c", (".c",), ("tree_sitter_c", "language"), {"function_definition", "struct_specifier", "enum_specifier"}, {"function_definition"}, runner="c", **_c),
    Language("cpp", (".cpp", ".cc", ".cxx", ".hpp", ".hh", ".hxx", ".h", ".cu", ".cuh", ".inl", ".metal"), ("tree_sitter_cpp", "language"),
             {"function_definition", "class_specifier", "struct_specifier", "enum_specifier", "namespace_definition"}, {"function_definition"}, runner="cpp", **_c),
)
