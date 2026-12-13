# AI-Review (`aigit`)

A quality gate that sits between you and `git push`. Before code reaches `origin`, it runs **deterministic checks** (linters, security scanners, dependency audit) and **LLM review** (a model that judges the findings and reviews the code you changed), then **blocks the push** if something serious is found. Every problem it reports comes with a proposed fix, which it tests in a throw-away copy of your project before you ever see it.

Everything runs on your machine. The GUI, the database and the reports are local; code leaves the PC only if you point it at a cloud model and say so explicitly.

> **Status:** the engine and the command line are working and tested (phases 0 to 3 of the plan). The React GUI, ticket integration (Jira), test generation and the analyzers for languages other than Python are planned and **not built yet**. See [What is and is not there](#what-is-and-is-not-there).

## How it works

```
scope (commit / range / staged / directory / whole project)
  → language detection
  → deterministic analyzers            Ruff, Bandit, Gitleaks
  → dependency audit                   OSV.dev + CISA KEV + EPSS, state kept between runs
  → LLM stage (optional)               triage → review sessions per unit of code → judge
  → state per finding                  false positive / accepted risk / debt survive between reviews
  → gate                               exit code 1 blocks the push
  → review document                    Markdown with Mermaid diagrams, exportable
```

The pre-push hook calls the same pipeline, so a plain `git push` is gated too. If aigit itself fails, the push is **not** blocked (fail-open); `AIGIT_SKIP=1 git push` bypasses it on purpose.

## What it checks

**Deterministic (no model needed)**
- **Python code:** Ruff (bugs, style) and Bandit (security). Severity is mapped to `info … critical`.
- **Secrets:** Gitleaks, when installed (a missing tool is reported and skipped, never silently ignored).
- **Dependencies:** an inventory built from `requirements*.txt`, `poetry.lock`, `uv.lock`, `package-lock.json`, `Cargo.lock`, `pom.xml`, `packages.lock.json` / `*.csproj` and `go.mod`/`go.sum`, checked against **OSV.dev**. Severity is raised when the vulnerability is in the **CISA KEV** list (actively exploited) and EPSS is shown. The result is stored per `(ecosystem, name, version)`: a library already verified is not checked again until its record expires (14 days by default) or you ask (`aigit deps --recheck`). Different versions of the same library are separate entries. Unpinned versions are reported as *unverified*, never as clean.

**Generative (a model of your choice)**
- **Triage:** the model looks at each static finding in its code and says *real*, *false positive* or *uncertain*, with a reason.
- **Review lenses:** simplicity, application security and architecture (design patterns, with before/after class diagrams). One call per lens per **unit of code** (the function or class containing the changed lines, found with tree-sitter), not per file, so each check stays focused. Lenses are Markdown files you can override per project in `.aigit/lenses/`.
- **Judge:** a second, skeptical pass that confirms or refutes the serious findings.
- **Your own rules, `reviews.md`:** a Markdown file at the project root where the team writes extra review criteria in plain language. The model **splits it into separate review sessions** (one theme each, run as their own calls with only their own instructions), so a long list of requests does not get diluted. The split is redone automatically when the file changes, and on request (`aigit plan refresh`). Requests that cannot be checked by reading code are listed as such instead of being silently dropped.

LLM findings are **advisory by default**: they appear in the report and never block. In `blocking` mode they block only above a confidence and severity threshold, and only for lenses marked blocking.

## Fixes that are tested before you see them

```
aigit fix propose <fingerprint>     # the model proposes a change, possibly across several files
aigit fix show <id>                 # explanation, checks, unified diff
aigit fix apply <id>                # writes it to your working tree; never commits
```

The model answers with search-and-replace edits (`old` → `new`) that must match **exactly once** in files it was shown, which makes them far more reliable than free-form patches. Nothing touches your project until `apply`. Before that, the proposal is tried in a temporary copy:

| Check | Meaning |
|---|---|
| syntax | tree-sitter / `compile` on every changed file |
| problem resolved | the same analyzer no longer reports it (for model findings, a second opinion) |
| no new problems | the analyzers find nothing new of medium severity or more |
| tests | your tests run; a failure counts only if the tests passed before |

The result is `verified`, `partial`, `unverified` or `failed`; `failed` and `unverified` need `--force` to apply. The code graph supplies the callers of the changed code, so a fix can update them too.

## Context that follows the code

A tree-sitter graph of symbols, imports and references (Python, Java, JavaScript/TypeScript, Rust, C# and Go) decides which neighbouring code to show the model next to each unit: what the unit calls and who calls it. In `auto` mode it follows the graph while cohesion stays above a threshold; in `depth` mode it follows N hops. References are by name and weighted by proximity (same file or imported file > same folder > unique name), and an ambiguous name is dropped instead of guessed. Sensitive files are never used as context.

## Privacy and safety

- **Cloud is opt-in.** A cloud provider (and CLI subscriptions such as Codex or Claude, which also send code out) is refused unless `llm.cloud_consent: true`.
- **Secrets are stripped** from every prompt (keys, tokens, passwords, private-key blocks), and `.env`, `*.pem`, `id_rsa`, `credentials.json` and the like are never sent at all.
- **Code is data, not instructions.** Prompts say so, and model output is validated: invented line numbers are discarded, invalid JSON is retried once, edit targets are restricted to files that were shown.
- **aigit never loads a model into GPU memory on its own initiative.**
- **Responses are cached** per model, role, lens and prompt, and every call is logged (tokens, time, cached or not). A per-review call budget caps the cost.

## Install

```
git clone https://github.com/nuspy/AI-Review
cd AI-Review
python -m venv .venv && .venv\Scripts\activate        # Windows; use bin/activate elsewhere
pip install -e ".[llm,analyzers,test]"
```

The LLM stage connects through [llmswitch](https://github.com/nuspy/llmswitch) (`pip install -e path/to/llmswitch`), which handles local servers (LM Studio, vLLM, llama.cpp), pay-per-use APIs and CLI agents behind one registry.

In the project you want to protect:

```
aigit install                      # pre-push hook, .aigit/config.yml, a reviews.md template
aigit llm add lmstudio --model <name> --id local
aigit llm use all local            # or a different provider per role: triage, review, judge, fix, study
aigit llm status
aigit review --scope staged        # or range:A..B, commit:SHA, dir:path, all
git push                           # now gated
```

## Commands

| Command | What it does |
|---|---|
| `aigit install` / `uninstall` | pre-push hook (chains any existing one); `--pre-commit` adds the optional pre-commit hook |
| `aigit review --scope …` | run a review now (`--llm off\|advisory\|blocking`, `--no-deps`, `--sarif`, `--json`) |
| `aigit findings` / `gate` | list the last findings; exit code 1 if blocked |
| `aigit mark <fp> false-positive\|accepted\|deferred` | grey a finding out: it stays in the list and stops blocking |
| `aigit baseline` | freeze existing problems as debt so only new ones block |
| `aigit deps [--recheck]` | library status from the saved state, or re-verify |
| `aigit fix propose\|show\|apply\|discard\|list` | verified fixes, applied only on your say-so |
| `aigit spec init\|show\|open` · `aigit plan show\|refresh` | `reviews.md` and its review sessions |
| `aigit llm status\|add\|use\|test\|lenses` | providers, roles, lenses |
| `aigit report` · `aigit export --format md\|md-img\|html\|pdf\|sarif\|json\|bundle` | the review document |
| `aigit push` / `commit` | `git push` / `git commit` with the checks |

## The review document

Every review writes a Markdown document: what was done, what was found, what changed, what was **not** changed and why (blocking, passable, pre-existing, false positive, accepted risk, deferred). It includes Mermaid diagrams: code dependencies with the severity written in each node (not colour alone), classes, libraries with KEV/EPSS flags, the flow of the review, and the neighbourhood of every blocking problem. `aigit export` renders the diagrams locally (bundled Mermaid and a headless Chrome/Edge) into Markdown with SVG images, a single-file HTML, a PDF, SARIF 2.1.0 (for IDEs and GitHub code scanning), JSON, or a zip of everything.

## What is and is not there

**Working and tested** (90+ automated tests; hook, report and export also exercised end to end on a real repository with a bare remote):
pre-push gate, Ruff/Bandit/Gitleaks analyzers, dependency audit with persisted state, baseline, false-positive handling, SARIF, review document and exports, LLM stage (triage, lenses, judge, cache, redaction, cloud consent), code graph and context expansion, verified multi-file fixes, `reviews.md` sessions.

**Not built yet:**
- The React GUI (sortable, filterable lists with AND/OR/NOT, accordions for related code and multi-file diffs, settings, buttons for the actions above). The commands exist; the GUI will call the same code.
- Ticket integration (Jira Cloud and Data Center first, behind a provider interface): checking code against a ticket's acceptance criteria, post-push updates and a pre-study of a ticket. Every ticket action will require explicit human approval.
- Analyzers for Java/Spring, Rust, C#, JS/TS and Go (the graph, units and dependency audit already cover them; the linters and SAST adapters do not).
- Generated tests, a test-coverage gate, Semgrep, and an agent skill.

**Honest limits:** the LLM stage has been exercised against a simulated OpenAI-compatible server, not yet against a real model, so confidence thresholds and prompt sizes are untuned. The code graph links references by name and is not a type checker. The PDF export has been validated structurally but its pages have not been inspected by eye.

## Layout

```
src/aigit/        engine: pipeline, analyzers, deps, llm (gateway, stage, lenses, units, redact),
                  graph, context, fixes, spec, plan, report, store, hooks, cli
src/aigit/lenses/ built-in review lenses (Markdown with a YAML header)
tests/            pytest suite
docs/             task diary
```

Requires Python 3.10+, `git`, and for the PDF/SVG export a Chrome or Edge install.
