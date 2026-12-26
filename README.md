<!-- DRAFT — not published. Notes for Pluto:
     - Robot-family banner placeholder below: robot at a gate/checkpoint, TaDaMoo family.
     - Install first. PyPI publication NOT claimed (not verified): install from source.
     - llmswitch dependency flagged honestly: LLM stage needs it; deterministic stage does not.
     - Honest state carried from current README: ticket systems tested against simulated
       servers, not yet real Jira/GitHub/GitLab/Linear.
-->

<p align="center"><img src="https://raw.githubusercontent.com/nuspy/tadamoo/master/docs/assets/readme/art/coding.webp" width="420" alt="TaDaMoo robot family"></p>

<p align="center"><b>AI-Review</b> (<code>aigit</code>)</p>

<p align="center"><b>The review that happens before the push, not after the incident.</b></p>

Every team has the same hole: code is reviewed after it reaches the remote — in a pull request nobody reads carefully, or in production. `aigit` sits between you and `git push`. Before anything reaches `origin`, it runs deterministic checks (linters, security scanners, dependency audit) and an LLM review of the code you actually changed, then blocks the push if something serious is found. Every problem comes with a proposed fix — tested in a throw-away copy of your project before you ever see it.

Everything runs on your machine: the GUI, the database, the reports. Code leaves the PC only if you point it at a cloud model and say so explicitly. No account, no SaaS, no code uploaded to be judged.

<p align="center">part of the <a href="https://tadamoo.com">TaDaMoo</a> family<br><sub>⭐ Like it? A star helps other people find it.</sub></p>


<br clear="right">

## Install

<img align="right" width="180" src="https://raw.githubusercontent.com/nuspy/tadamoo/master/docs/assets/readme/art/settings.webp" alt="Robot installing the review gate">


Python 3.10+. Install from source:

```
git clone https://github.com/nuspy/AI-Review && cd AI-Review
pip install -e ".[analyzers,gui]"     # Ruff, Bandit, coverage + the local GUI
aigit install                          # installs the pre-push hook in your project
aigit review                           # or run a review by hand, any time
aigit gui                              # local page on 127.0.0.1
```

The deterministic stage needs no model and no network. The LLM stage is optional and uses a model you choose — local, or a provider you configure; it is wired through the author's `llmswitch` library, which today you install alongside (see Honest limits). If `aigit` itself fails, the push is **not** blocked (fail-open — a broken gate must not become a wall); `AIGIT_SKIP=1 git push` bypasses it on purpose, in the open.


<br clear="right">

## How it works

<img align="right" width="180" src="https://raw.githubusercontent.com/nuspy/tadamoo/master/docs/assets/readme/art/plans.webp" alt="Robot planning the review pipeline">


```
scope (commit / range / staged / directory / whole project)
  → language detection
  → deterministic analyzers            Ruff, Bandit, Gitleaks, …
  → dependency audit                   OSV.dev + CISA KEV + EPSS, state kept between runs
  → LLM stage (optional)               triage → review sessions per unit of code → judge
  → state per finding                  false positive / accepted risk / debt survive between reviews
  → gate                               exit code 1 blocks the push
  → review document                    Markdown with Mermaid diagrams, exportable
```

The pre-push hook calls the same pipeline, so a plain `git push` is gated too. **You decide** the scope, what severity blocks, per analyzer, and whether the model may block at all.


<br clear="right">

## What it checks, concretely

<img align="right" width="180" src="https://raw.githubusercontent.com/nuspy/tadamoo/master/docs/assets/readme/art/lists.webp" alt="Robot checking code concretely">



<br clear="right">

### Deterministic — no model needed

<img align="right" width="180" src="https://raw.githubusercontent.com/nuspy/tadamoo/master/docs/assets/readme/art/skill.webp" alt="Robot running deterministic analyzers">


- **Python:** Ruff (bugs, style) and Bandit (security), severity mapped to `info … critical`. Optional test coverage with two thresholds — whole project and the executable lines your push touches — reporting uncovered new lines file by file; a failing test is a finding of its own. Off by default, because it runs your test suite: you switch it on.
- **Go:** `go vet`, plus staticcheck and gosec when installed, per module; build errors are reported, not swallowed.
- **Rust:** `cargo clippy` per crate. First run compiles, so it is slow; later runs use the build cache.
- **C#:** `dotnet build` with the .NET analyzers (CAxxxx security and quality rules) and compiler warnings.
- **JavaScript/TypeScript:** your project's own ESLint with your own configuration. `aigit` never downloads code from the network inside a hook: without ESLint or a config, it says why and skips.
- **Java:** PMD, reading sources without compiling — built for Spring/Maven projects whose dependencies are not resolved here.
- **Any language:** Semgrep (off by default; a local rules file works offline) and Gitleaks for secrets when installed. A missing tool is reported and skipped, never silently ignored — the review document lists which tool ran, which was skipped and why, and which failed.
- **Dependencies:** inventory from `requirements*.txt`, `poetry.lock`, `uv.lock`, `package-lock.json`, `Cargo.lock`, `pom.xml`, `packages.lock.json`, `go.mod`/`go.sum`, checked against **OSV.dev**. Severity rises when the vulnerability is in the **CISA KEV** list (actively exploited), EPSS is shown, and optionally a public Exploit-DB exploit raises it further. Results are stored per `(ecosystem, name, version)`: a library already verified is not rechecked until its record expires (14 days by default) or you ask. Unpinned versions are reported as *unverified*, never as clean.


<br clear="right">

### Generative — a model of your choice

<img align="right" width="180" src="https://raw.githubusercontent.com/nuspy/tadamoo/master/docs/assets/readme/art/council.webp" alt="Robot council reviewing code">


- **Triage.** The model reads each static finding in its code and says *real*, *false positive* or *uncertain*, with a reason — so you stop wading through linter noise by hand.
- **Review lenses.** Ten ship with the tool, each a separate call per **unit of code** (the function or class containing the changed lines, found with tree-sitter), not per file, so every check stays focused and the model sees the code that calls it and the code it calls. On by default: simplicity, application security, architecture. Available in Settings: design patterns (with before/after class diagrams), deployment and operability, library usage, test quality, performance and concurrency, correctness and error handling, API and backward compatibility. Lenses are Markdown files you can override per project. Only the security lens can block; the others advise.
- **Judge.** A second, skeptical pass confirms or refutes the serious findings before they reach you.
- **Your team's rules, `reviews.md`.** Write extra criteria in plain language at the project root. The model **splits the file into separate review sessions**, one theme each, so a long list does not get diluted; the split is redone when the file changes. Requests that cannot be checked by reading code are listed as such instead of silently dropped.

LLM findings are **advisory by default**: they appear in the report and never block. In `blocking` mode they block only above a confidence and severity threshold you set, and only for lenses marked blocking. Secrets are stripped from prompts, sensitive files are never sent, and cloud models — CLI subscriptions included — need an explicit consent setting before a single line leaves the machine.


<br clear="right">

## Fixes that are tested before you see them

<img align="right" width="180" src="https://raw.githubusercontent.com/nuspy/tadamoo/master/docs/assets/readme/art/evolve.webp" alt="Robot testing a proposed fix">


```
aigit fix propose <fingerprint>     # the model proposes a change, possibly across several files
aigit fix show <id>                 # explanation, checks, unified diff
aigit fix apply <id>                # writes it to your working tree; never commits
```

The model answers with search-and-replace edits that must match **exactly once** in files it was shown — far more reliable than free-form patches. Nothing touches your project until `apply`. Before that, the proposal is tried in a temporary copy: syntax on every changed file, the same analyzer no longer reporting the problem, no new problems of medium severity or more, and your tests run (a failure counts only if the tests passed before). The result is `verified`, `partial`, `unverified` or `failed`; the last two need `--force`. The code graph supplies the callers of the changed code, so a fix can update them too. **You decide** every application; `aigit` never commits.


<br clear="right">

## Tickets, tests, and the GUI

<img align="right" width="180" src="https://raw.githubusercontent.com/nuspy/tadamoo/master/docs/assets/readme/art/desktop.webp" alt="Robot at the local review GUI">


`aigit` reads the Jira, GitHub, GitLab or Linear issue named in your branch or commits, turns it into acceptance criteria, checks the diff against each one, and writes a pre-study — code involved, plan, questions, Mermaid diagrams, even a proposed implementation as a diff. Proposed comments or status changes are sent only after you approve them one by one. It also proposes tests for changed functions, kept only if they fail when the function is emptied, and written only when you accept them.

`aigit gui` opens a local page on `127.0.0.1`, guarded by a per-launch token and a Host check. Problems sorted by severity in words as well as colour; false positives stay visible, greyed out, and never block; a fix shown as a GitHub-style diff you can edit inline before applying; libraries with their state and last verification; your `reviews.md` rules and the sessions derived from them; export to HTML, Markdown, PDF, SARIF or JSON. The same actions exist as commands, and a skill lets an AI agent run them in JSON — this tool is built to be driven by agents as well as by you.

State survives between reviews: a finding you marked false positive, accepted risk or deferred stays marked, greyed out, and never blocks again. A gate that re-alarms on settled decisions trains people to bypass it; this one remembers.


<br clear="right">

## Honest limits

<img align="right" width="180" src="https://raw.githubusercontent.com/nuspy/tadamoo/master/docs/assets/readme/art/vault.webp" alt="Robot guarding honest limits">


- **Ticket integrations are built and tested against simulated servers**, not yet against a real Jira, GitHub, GitLab or Linear (Linear is the least certain). The analyzers, by contrast, were all run for real, and an acceptance script drives the real program — hook, remote, GUI at three widths.
- **The LLM stage depends on `llmswitch`**, the author's provider-routing library, installed alongside rather than from a package index today. The deterministic gate works without it.
- First Rust run compiles; coverage runs your whole test suite when enabled; Semgrep's default rules download from a registry (a local rules file avoids that).
- An LLM review is judgement, not proof: that is why findings are advisory by default, a skeptical judge re-checks the serious ones, and only thresholds you set can block.
- It is a young tool by one author, version 0.1.0. Expect sharp edges; the fail-open design means a bug in `aigit` never stops your push.


<br clear="right">

## State

<img align="right" width="180" src="https://raw.githubusercontent.com/nuspy/tadamoo/master/docs/assets/readme/art/handshake.webp" alt="Robot handshake on current state">


Working and tested: engine, command line, pre-push gate, deterministic analyzers for the main languages, dependency audit with memory, LLM triage/lenses/judge, tested fixes, local GUI, exports. Built and tested against simulated servers: ticket integration, pre-study, test generation. Not yet: real ticket-system validation, package-index distribution.

<br clear="right">

---

*AI-Review is part of a small solar system of local-first AI products by Andrea Taini — the harness that runs the agents is [TaDaMoo](https://tadamoo.com); this is the gate that checks their code, and yours, before it ships.*
