"""Finto Maven / Gradle / dotnet per provare il collegamento (comandi, cartelle, esiti) dei test generati per Java e C# senza gli strumenti veri.

Lo chiamano gli script `mvnw` / `dotnet` finti: `python fakebuild.py java|cs <argomenti dello strumento>`. Il «test» da provare dice cosa deve succedere
con un commento: `fake:needs-impl` (fallisce se il codice e' svuotato, cioe' un test serio), `fake:wrong` (fallisce sempre), `fake:compile-error`,
`fake:offline` (mancano le dipendenze); senza commenti passa sempre (un test debole). Ogni chiamata si annota in $FAKEBUILD_LOG.
"""
import json
import os
import pathlib
import sys

mode, args = sys.argv[1], sys.argv[2:]
cwd = pathlib.Path.cwd()
if os.environ.get("FAKEBUILD_LOG"):
    with open(os.environ["FAKEBUILD_LOG"], "a", encoding="utf-8") as f:
        f.write(json.dumps({"cwd": cwd.as_posix(), "args": args}) + "\n")

if mode == "java":
    cls = next((a.split("=", 1)[1] for a in args if a.startswith("-Dtest=")), None) or args[args.index("--tests") + 1].split(".")[-1]
    tests = list(cwd.rglob(cls + ".java"))
    main = [p for p in cwd.rglob("*.java") if "src/main" in p.as_posix()]
else:
    cls = next(a for a in args if a.startswith("FullyQualifiedName~")).split("~", 1)[1]
    root = cwd.parents[1]
    tests = list(root.rglob(cls + ".cs"))
    main = [p for p in root.rglob("*.cs") if p not in tests]

if not tests:
    print("No tests were executed" if mode == "java" else "No test matches the given testcase filter")
    sys.exit(1)
body = tests[0].read_text(encoding="utf-8")
if "fake:offline" in body:
    print("Could not resolve dependencies for project" if mode == "java" else "error NU1101: Unable to find package xunit")
    sys.exit(1)
if "fake:compile-error" in body:
    print("[ERROR] COMPILATION ERROR :" if mode == "java" else "error CS0103: The name 'x' does not exist")
    sys.exit(1)
if "fake:wrong" in body:
    print("Tests run: 1, Failures: 1, Errors: 0" if mode == "java" else "Failed!  - Failed: 1, Passed: 0")
    sys.exit(1)
emptied = any("svuotato per la prova di mutazione" in p.read_text(encoding="utf-8") for p in main)
if emptied and "fake:needs-impl" in body:
    print("Tests run: 1, Failures: 1, Errors: 0" if mode == "java" else "Failed!  - Failed: 1, Passed: 0")
    sys.exit(1)
print("Tests run: 1, Failures: 0, Errors: 0" if mode == "java" else "Passed!  - Failed: 0, Passed: 1")
sys.exit(0)
