# AI-Review (`aigit`): reference

Everything in detail. For what it is and why, see the [README](../README.md).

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
- **Python:** Ruff (bugs, style) and Bandit (security). Severity is mapped to `info … critical`.
- **Go:** `go vet` (ships with Go), plus staticcheck and gosec when installed. Run per module, build errors are reported.
- **Rust:** `cargo clippy` (rustc warnings and errors included), per crate. The first run compiles, so it is slow; later runs use the build cache.
- **C#:** `dotnet build` with the .NET analyzers (CAxxxx security and quality rules) and the compiler warnings (CSxxxx).
- **JavaScript and TypeScript:** your project's own ESLint, with your own configuration. aigit never downloads code from the network inside a hook: without ESLint installed or a configuration it says why and skips.
- **Java:** PMD, which reads sources without compiling (good for Spring/Maven projects whose dependencies are not resolved here).
- **Any language:** Semgrep (off by default: `p/default` downloads its rules from a registry, a local rules file works offline; it installs with pip on Windows too).
- **Test coverage (Python):** runs your tests under `coverage` and checks two thresholds, `min_total` (whole project) and `min_changed` (the executable lines your push touches), reporting the uncovered new lines file by file; a failing test is a finding of its own. Off by default because it runs the test suite (`analyzers.coverage.enabled: true`, thresholds in `.aigit/config.yml`; `0` means do not check).
- **Secrets:** Gitleaks, when installed (a missing tool is reported and skipped, never silently ignored).

Tools are found in the `PATH`, in Go's and Cargo's bin folders, or at `analyzers.<name>.path` in `.aigit/config.yml`. Build-based tools report the whole project, but only the files of the push are kept; `blocking_from` per analyzer decides what blocks. Which tool ran, was skipped (and why) or failed is listed in the review document.
- **Dependencies:** an inventory built from `requirements*.txt`, `poetry.lock`, `uv.lock`, `package-lock.json`, `Cargo.lock`, `pom.xml`, `packages.lock.json` / `*.csproj` and `go.mod`/`go.sum`, checked against **OSV.dev**. Severity is raised when the vulnerability is in the **CISA KEV** list (actively exploited) and EPSS is shown. Optionally (`deps.sources: [osv, kev, epss, exploitdb]`, off by default because the first use downloads a 10 MB list that is then kept for a week) a **public exploit in Exploit-DB** raises it one more level and is shown in the message and the GUI; the list was parsed for real (28,000+ CVEs). The result is stored per `(ecosystem, name, version)`: a library already verified is not checked again until its record expires (14 days by default) or you ask (`aigit deps --recheck`). Different versions of the same library are separate entries. Unpinned versions are reported as *unverified*, never as clean.

**Generative (a model of your choice)**
- **Triage:** the model looks at each static finding in its code and says *real*, *false positive* or *uncertain*, with a reason.
- **Review lenses:** ten ship with the tool, asked together (or one at a time, `llm.lenses_per_call`) about each **unit of code** (the function or class containing the changed lines, found with tree-sitter), not per file, so every check stays focused. On by default: simplicity, application security and architecture. Available to switch on in Settings: design patterns (a catalogue with *how to recognise it* and *how to transform it*, with before/after class diagrams), deployment and operability, library usage, test quality, performance and concurrency, correctness and error handling, API and backward compatibility. Lenses are Markdown files you can override per project in `.aigit/lenses/`. Only the security lens can block; the others advise.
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

The result is `verified`, `partial` (nothing breaks, but a check could not run or one of the problems stays), `unverified` or `failed` (it breaks something or solves nothing). A change for several problems says which ones it solves; the others stay open after it is applied. `failed` and `unverified` need `--force` to apply. The code graph supplies the callers of the changed code, so a fix can update them too.

- **Joined.** Problems in the same function, or within `fixes.join_gap` lines, get one change, up to `fixes.join_max_lines` lines and `fixes.join_max_problems` problems; beyond that they are queued one after the other.
- **Revised.** `aigit fix revise <id> --say "…"` writes it again on the code of today with what you said, added to what you said before; `--without <fingerprint>` leaves a problem out. `aigit fix discard <id> --why "…"` refuses it.
- **State.** Every change keeps the text of the files it was made for. At each reading it is compared with the code of today: `proposed` (still fits, also if the lines moved), `partial`, `stale` (must be made again), `obsolete` (the problem is gone), `applied`, `discarded`, `replaced`. After an accepted change the stale ones are made again (`fixes.redo`).
- **All at once.** `aigit fix all [--min-severity medium]` prepares a change for every open problem; it is also the fourth level of a review (`--steps fixes`).

## Functions nobody calls

`aigit orphans find` looks for functions and methods that no code names, in Python, Java, JavaScript/TypeScript, Rust, C# and Go, and leaves out what is reached in other ways (decorated, entry points, names written in other files, pages and configuration). For each one it picks the connected functions that look most like it, by name, description and body, and searches the git history for the commit that removed the last call (`analyzers.orphans.history`). The model then says what it does, which connected function does the same, the difference, and one verdict: `lost`, `never_connected`, `replaced`, `leftover`, `called`.

## Repeated structures

`aigit patterns find` groups near-identical functions (`similarity`, `min_lines`), chains of comparisons on the same value (`min_branches`), classes with the same methods and no common base (`family_methods`) and parameters that travel together (`clump_params`, `clump_functions`), all under `analyzers.patterns`. The model reads every place of a group and answers with the pattern that joins them, the plan, the gain, or that it is better left alone. `--deep` also runs the `patterns` lens over every piece of code. A change proposed for a group covers all its places.

## Coverage (Python)

`aigit coverage --run` runs the tests under `coverage` on every tracked file, also those no test imports (if the project has its own coverage configuration, that one is used), and keeps the result in `.aigit/coverage.json`. `aigit coverage` shows folders, files and the functions with most lines never run. `aigit tests generate --uncovered --limit N` writes tests for them, the most neglected first.

## The GUI

`aigit gui` opens a local page on `127.0.0.1` (a per-launch token and a Host check guard it against other sites in your browser). It is React with no build step, mobile-first (checked at 360 and 390 px wide: no horizontal page scroll, touch targets of 44 px or more, a five-item bottom bar on phones), with a light and a dark theme.

- **Problems:** the last review, sorted by severity and written out in words as well as colour. The filter takes words separated by spaces as AND, `a|b` as OR and `-word` as NOT, with switches for case, whole word and regular expression. False positives stay in the list, greyed out. **Export** downloads the review as HTML, Markdown, PDF, SARIF, JSON or a zip, and **Compare** shows what is new, fixed or unchanged against an earlier review.
- **New review:** pick what to review (staged changes, a commit, from a commit to today, one or more folders, the whole project), see how many files and changed lines that is, choose the levels (tools, tests, model, changes), what the model looks for and how it is asked, and start it. It runs in a process of its own, shown live: the tools that ran and those that could not, the pieces of code done, the findings as they arrive. It can be stopped; a run started by an agent is shown too.
- **Proposed changes, Patterns, Functions nobody calls, Tests and coverage:** a page each, next to the problems, with a button that starts the search and the decisions on every card.
- **A problem:** the code with the offending lines marked, the model's reasoning, buttons for *false positive / accepted risk / defer*, **propose a change**, and an accordion with the **related code** (who calls this code and what it calls), by cohesion or by a fixed number of hops you choose.
- **A fix as a GitHub-style diff:** light green and red lines, old and new line numbers, `+` and `-` signs, `@@` hunk headers and the changed words highlighted inside a line. Per file you can **edit it inline** (the edit is saved on its own and never touches your project), **restore** the model's version, or **replace just that file**; **replace all** writes every file. Writing always asks for a second click, and a failed or unverified fix needs an explicit "apply anyway". After an edit the checks are marked stale; **Verify again** re-runs them in the temporary copy on your text.
- **Libraries:** every library and version with its state (vulnerable, clean, unverified), severity, the CISA KEV flag, the version that fixes it, when it was last verified and whether that came from the saved state. Opening the page never uses the network; **Recheck** does, for one library or all.
- **Rules (`reviews.md`):** view and edit the file, see the review sessions the model derived from it, and rebuild them with a button.
- **Charts:** a collapsible «Grafici» panel above the list: open problems by category stacked by severity (every segment carries its number, and a text line under the bar names the severities, so colour is never the only signal), and problems by folder; tapping a folder filters the list.
- **Settings:** what blocks the push, the model controls (mode, thresholds, budgets, cloud consent behind a confirmation), the related-code mode and depth, library rules, fix behaviour, the lenses, each analyzer, which provider serves each role (and **adding, testing and removing providers**: the key is stored in aigit's local registry outside the repository and never sent back to the page; a cloud provider stays unused until you give the cloud consent), the **text of each lens** (edited in place: saved as a file in `.aigit/lenses/` that you can commit, validated before saving, with «restore default»), and installing or removing the git hooks. Every change is validated and written to `.aigit/config.yml`; commands and paths cannot be set from the page.

The review document uses the same diff: a `diff` block that GitHub colours by itself in Markdown, and the same table in the HTML export. The same actions exist as commands: `aigit review`, `aigit fix show|apply [--file path]|discard`, `aigit deps --recheck`, `aigit export`, `aigit install`, `aigit spec open`, `aigit plan refresh`.

## Context that follows the code

A tree-sitter graph of symbols, imports and references (Python, Java, JavaScript/TypeScript, Rust, C# and Go) decides which neighbouring code to show the model next to each unit: what the unit calls and who calls it. In `auto` mode it follows the graph while cohesion stays above a threshold; in `depth` mode it follows N hops. References are by name and weighted by proximity (same file or imported file > same folder > unique name), and an ambiguous name is dropped instead of guessed. Sensitive files are never used as context.

## Privacy and safety

- **Cloud is opt-in.** A cloud provider (and CLI subscriptions such as Codex or Claude, which also send code out) is refused unless `llm.cloud_consent: true`.
- **Secrets are stripped** from every prompt (keys, tokens, passwords, private-key blocks), and `.env`, `*.pem`, `id_rsa`, `credentials.json` and the like are never sent at all.
- **Code is data, not instructions.** Prompts say so, and model output is validated: invented line numbers are discarded, invalid JSON is retried once, edit targets are restricted to files that were shown.
- **aigit never loads a model into GPU memory on its own initiative.**
- **Responses are cached** per model, role, lens and prompt, and every call is logged (tokens, time, cached or not). A per-review call budget caps the cost.

## Acceptance run on the real program

`python tools/acceptance.py` starts the real thing and checks it, one case after another: a repository with a real bare remote and the installed pre-push hook (a normal `git push` is blocked, then lets through once the finding is marked), the `aigit` commands as processes with their JSON read back, SARIF and the HTML document with drawn diagrams, tickets against a Jira stand-in (nothing written before approval), the push finalizer through the real hook and a real bare remote, drafts and email against a real local SMTP socket, links, `sync` and the signed webhook receiver, Azure DevOps and YouTrack connections, an implementation applied on a new branch, the reverse sync of a closed ticket (create, close on the stand-in, `sync`, `reconcile`, `--apply`, reopen), generated tests (Python, and Go, JavaScript, TypeScript and Rust with the real `go test`, `node --test` and `cargo test`) with a stand-in model, the built wheel imported on its own, and the GUI launched and opened in headless Chrome/Edge at 1280, 390 and 360 px (measured for horizontal scroll and the five-item bottom bar, plus screenshots). It ends by opening a review page with one note box per case: empty means passed, «Pubblica» saves a `.md` with only the cases you flagged.

It found three real defects that unit tests had missed: parallel requests to the GUI failed with 500 half of the time (a SQLite connection shared across threads), `gate.block_from` did nothing for analyzers because each carried its own default, and the «New review» page scrolled sideways on a phone because of a long commit message in a drop-down.

## Install

```
git clone https://github.com/nuspy/AI-Review
cd AI-Review
python -m venv .venv && .venv\Scripts\activate        # Windows; use bin/activate elsewhere
pip install -e ".[llm,gui,analyzers,test]"
```

The LLM stage connects through [llmswitch](https://github.com/nuspy/llmswitch) (`pip install -e path/to/llmswitch`), which handles local servers (LM Studio, vLLM, llama.cpp), pay-per-use APIs and CLI agents behind one registry.

**As a command available everywhere (pipx).** From the clone: `pipx install ".[gui,analyzers]"` (the `analyzers` extra brings Ruff, Bandit and coverage into the same environment), then `pipx inject aigit-review path/to/llmswitch`. I ran this in clean temporary folders: the command installs, `aigit install` writes a hook that points at the pipx environment, and a review finds the planted `eval()`. That run found a missing dependency (`tomli` on Python 3.10), now declared and guarded by a test that compares every import with `pyproject.toml`. **Standalone executable.** `python tools/build_exe.py` builds a single `aigit.exe` (about 15 MB, PyInstaller, in a temporary environment). I built it and used it for real: `aigit install` writes a hook that calls the exe, a push is blocked when Bandit (found on the PATH) reports a problem, and `aigit gui` serves the page. It does not contain Python, pytest, Ruff, Bandit, Gitleaks or Go: tools are found on the PATH, and running pytest (fix verification, generated tests) needs a Python on the PATH. Built and tried on Windows only. `llmswitch` is not on PyPI, so the `[llm]` extra only resolves where it is installed.

In the project you want to protect:

```
aigit install                      # pre-push hook, .aigit/config.yml, a reviews.md template
aigit llm add lmstudio --model <name> --id local
aigit llm use all local            # or a different provider per role: triage, review, judge, fix, study
aigit llm status
aigit review --scope staged        # or range:A..B, commit:SHA, dir:path,path, all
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
| `aigit fix propose\|all\|show\|revise\|apply [--file path]\|discard\|list` | proposed changes, applied only on your say-so |
| `aigit orphans find\|list` · `aigit patterns find [--deep]\|list` | functions nobody calls; repeated structures |
| `aigit coverage [--run]` | what the tests never run |
| `aigit mcp` | the MCP server |
| `aigit gui [--open spec\|finding/N\|fix/N]` | the local GUI |
| `aigit spec init\|show\|open [--editor]` · `aigit plan show\|refresh` | `reviews.md` (opens in the GUI) and its review sessions |
| `aigit llm status\|add\|use\|test\|lenses` | providers, roles, lenses |
| `aigit report` · `aigit export --format md\|md-img\|html\|pdf\|sarif\|json\|bundle` | the review document |
| `aigit push` / `commit` | `git push` / `git commit` with the checks |
| `aigit ticket connect\|connections\|test\|show\|search\|keys\|criteria\|check\|study\|implement\|actions\|approve\|reject\|edit\|run` | tickets, see below |
| `aigit ticket ask\|drafts\|draft-edit\|draft-approve\|send\|mail-connect\|mail-test` | drafts of emails and comments, sent only after your approval |
| `aigit ticket link\|unlink\|links\|sync\|events\|webhook\|webhook-secret\|pushes` | tickets ↔ code, news on tickets, push follow-up |
| `aigit finalize` | after a push: waits for the remote, then plans (never runs) ticket actions |
| `aigit tests generate\|list\|show\|accept\|discard` | tests proposed by the model, proved in a copy, accepted by you |
| `aigit skill install\|show\|path` | the agent skill (see below) |

## Tickets (Jira, GitHub, GitLab, Linear, Azure DevOps, YouTrack)

aigit reads the ticket a push belongs to, turns it into a checklist of acceptance criteria, can ask the model whether the diff satisfies each one, and proposes what to write back to the ticket system. **Nothing is ever written to the ticket system without your approval**: every comment, status change, label or new ticket is created as a *planned action* and only runs after `aigit ticket approve`.

```
aigit ticket connect work --variant cloud --url https://acme.atlassian.net --user me@acme.com --token-env JIRA_TOKEN
aigit ticket connect dc   --variant datacenter --url https://jira.acme.local --token-env JIRA_PAT --criteria-field customfield_10042
aigit ticket test work
```

- **Two variants, both configurable.** Cloud uses REST v3 (documents in ADF, email + API token); Data Center/Server uses REST v2 (plain text, Personal Access Token as bearer, or basic). `--criteria-field` names the custom field that holds the acceptance criteria. Credentials live in `%LOCALAPPDATA%\aigit\tickets.json` (`~/.config/aigit/tickets.json` elsewhere), never in the repository; `--token-env` keeps the token out of every file.
- **Which ticket.** Keys (default `PROJ-123`, configurable regex) are taken from the branch name and the commit messages of the push. A push with no key can be ignored, warned about or blocked (`tickets.missing_ticket`).
- **Criteria.** Extracted by the model from the criteria field, the description, sub-tasks and comments (the ticket text is treated as data, secrets are stripped); without a model, rules read the field or the "Acceptance criteria" section. You can correct them by hand (`aigit ticket criteria PROJ-1 --set file.txt`) and your version is kept until you ask to redo it.
- **Conformance** (`tickets.conformance: true`). One model call compares the diff with each criterion: satisfied, partial, unsatisfied or *unverifiable*, with the file and line as evidence. Unmet criteria are findings (advisory; they block only with `tickets.block_unmet: true`), and changes that no criterion explains are listed as possible scope creep.
- **After the review**, according to `tickets.on.push_passed` / `push_blocked`, aigit plans: one summary comment per ticket (updated on the next push, never a new one; no source code in it), a status transition (found by target status name in the project's real workflow), labels, and a new ticket for each deferred problem (once per problem, linked to the original). `aigit ticket actions` lists them, `edit` rewrites a comment, `approve` / `reject` decide, `run` executes the approved ones. A newer plan for the same ticket supersedes one you have not approved.
- **GitHub Issues as the second system** (`aigit ticket connect gh --type github --repo owner/name --token-env GH_TOKEN`, `--url https://ghe.example.com/api/v3` for Enterprise). Its job was to prove the provider interface: it needed no change to the core. Differences it absorbs: keys are `GH-123` (prefix configurable, because `#123` cannot live in a GUI address); no acceptance-criteria field, so criteria come from an «Acceptance criteria» section of the description or from the model; the only «status» is open/closed, so the transitions are `Close` → *Closed* and `Reopen` → *Open*; search is GitHub's syntax, not JQL; pull requests are refused as tickets; there are no issue links, so «link» leaves a comment «Collegato a GH-n». Tested against a stand-in served over real HTTP (token, repository, 422 on bad bodies, rate limit with `Retry-After`) and **not run against github.com**.
- **GitLab and Linear as third and fourth systems.** `aigit ticket connect gl --type gitlab --project group/name --token-env GL_TOKEN` (`--url https://gitlab.example.com/api/v4` for self-managed; keys `GL-123` = the issue's internal number; real issue links via the `/links` API, with a comment as fallback) and `aigit ticket connect ln --type linear --team ENG --token-env LINEAR_KEY` (native keys such as `ENG-123`; the personal key goes in `Authorization` as is; transitions are the team's other workflow states; labels must already exist in the workspace). GitLab is tested against an HTTP stand-in like GitHub. **Linear is the weakest of the four**: it was written from the public documentation, every query is checked to be valid GraphQL by a test (`graphql-core`), but the field names were never confirmed against the real API, so expect to fix a detail on first use.
- **Proposed implementation** (`aigit ticket implement PROJ-12`, or «Proponi un'implementazione» in the pre-study panel): from the pre-study's plan and criteria the model proposes edits to the planned files (and new ones, tests included), through the very same machinery as fixes, so it is tried in a temporary copy, shown as an editable diff and applied per file only with your consent (`aigit fix apply`, `--force` if it could not be verified); it never commits. `aigit fix apply N --branch` (or «su un ramo nuovo» in the GUI) first creates the branch `PROJ-12-ticket-title` (or the name you give) with `git switch -c`, then writes the files there: your current branch is not touched and nothing is committed.
- **Azure DevOps and YouTrack as fifth and sixth systems.** `aigit ticket connect az --type azure --org myorg --project Shop --token-env AZ_PAT` (also Azure DevOps Server with `--url https://server/tfs/Collection`; keys `AZ-123` = the work item id; PAT as Basic; descriptions and comments are HTML, read as text and written escaped; criteria come from `Microsoft.VSTS.Common.AcceptanceCriteria`; there is no list of transitions, so the «transitions» are the states of the work item type and the server refuses a jump the process forbids; tags are `System.Tags`; real links via `System.LinkTypes.Related`) and `aigit ticket connect yt --type youtrack --url https://acme.youtrack.cloud --project SHOP --token-env YT_TOKEN` (native keys; permanent token as bearer; State/Type/Assignee are custom fields; states change with the command `State In Progress`, tags with `tag name`, links with `relates to PROJ-3`). Both were written from the vendors' documentation and run against HTTP stand-ins only.
- **Drafts, email and the log of what was sent.** From the pre-study questions `aigit ticket ask PROJ-12 [--channel email|comment|both] [--to a@b.com]` (or the buttons in the GUI) writes **drafts**: nothing leaves your PC. You read them, edit them (`draft-edit`; editing an approved draft makes it need approval again), and send ONE with `aigit ticket send ID --approve` or «Approva e invia» in the GUI, which asks again and refuses if the text changed after you read it. Email goes through your own SMTP server (`aigit ticket mail-connect --host smtp.acme.com --user me --password-env SMTP_PW --from me@acme.com`; stored outside the repository; `mail-test` logs in but sends nothing); comments go through the ticket system. Every send, successful or not, is in a log (`message_log`). Jira Cloud often hides users' addresses: use the comment channel or type the address yourself.
- **Ticket closed → problem «fixed» (reverse sync).** A ticket that aigit created for a deferred problem is remembered with that problem (`aigit ticket finding-link FP KEY` links an existing ticket by hand). When `ticket sync` or a webhook shows the ticket in a done state (`tickets.done_states`, default: done, closed, resolved, completed, fixed, verified, released and their Italian forms; «cancelled» or «won't do» is **not** a fix), `aigit ticket reconcile` lists the problems that would become «corretto»; `--apply` (or the button in the GUI «Ticket» tab) does it. It changes only the problem's state in this program, never anything in the ticket system, and it is your decision, like every marking. «Fixed» holds until the next review: if the problem is still in the code it comes back as it was. If the ticket is reopened, the proposal is to put the problem back exactly as it was (status and blocking).
- **Code linked by hand.** `aigit ticket link PROJ-12 --file src/auth.py --symbol login --reason "..."` (or the form in the pre-study panel): the file always appears first in that ticket's pre-study, even if neither the search nor the model finds it.
- **News on tickets, read-only.** `aigit ticket sync` re-reads the saved tickets and records new comments, status changes and edited text (`aigit ticket events`); the GUI shows them and, when they are newer than the pre-study, says that the study is old. `aigit ticket webhook` starts a separate receiver (`POST /hook/<connection>`, listening on 127.0.0.1) that checks the system's signature or secret (`webhook-secret` creates one; GitHub, GitLab, Linear, Azure and generic checks) and then only re-reads the named ticket. It is a separate server on purpose: the GUI refuses every request that is not local with its own token. To receive webhooks from the Internet you must expose the receiver yourself (a tunnel or a reverse proxy with HTTPS); aigit opens nothing by itself.
- **The second reading.** A model that sees a piece of a file often claims that something is missing when it is a few lines further. So every finding from `llm.judge_from` (medium) up is read again in front of the whole file (`llm.judge_lines`, 1500 lines, or the widest part around the piece): confirmed ones keep or change their severity, refuted ones become `info` and say why. All the claims of a piece go in one question.
- **After the push.** Git has no «after push» hook, so the pre-push hook starts `aigit finalize` detached (`tickets.finalize`): it waits until `git ls-remote` shows your SHA, then plans the actions of `tickets.on.merge_to.<branch>` (for example `main: {transition: Done}`, by default only if every criterion was judged satisfied); if the push never arrives (remote refused it, timeout) the «push passed» comment still waiting for approval is set aside. It only plans: approval and `run` are yours. `aigit ticket pushes` lists what it followed.
- **GUI tab «Ticket».** Tickets of the last review with their criteria and the model's verdict (icon + words, never colour alone), hand-editing of criteria, «Aggiorna da Jira» (read-only), and the planned actions: edit a comment, **Approva / Rifiuta** one by one, then **Esegui le approvate** after a confirmation that lists what will be written. Nothing is written by opening the tab.
- **Pre-study of a ticket** (`aigit ticket study PROJ-12 [--html]`, or the «Pre-studio» button in the GUI, also for a ticket that is not in any push). Before any code: the model reads the ticket (as data) and says what is asked, what is unclear or missing, which risks and **which questions to ask**; the project is searched, without a model, for the ticket's words and for commits that mention its key, and the model comments on those candidate files (it cannot name a file that was not found); then a plan with steps, patterns that really fit, impacts, one test scenario per criterion, risk and complexity (no time estimates: they would be invented). Output: `.aigit/studies/PROJ-12.md` with four Mermaid diagrams (request → criteria/files, code map, plan, expected behaviour), and `--html` / the GUI page with them drawn. Without a model you still get criteria and the code search, and the document says so. The questions become a **planned comment** that goes to the ticket only if you approve it like every other action. Nothing in a study writes to the ticket system.
- **The ticket system never blocks a push.** If it is down or the token expired, the review uses the saved copy of the ticket and says so.

```yaml
# .aigit/config.yml
tickets:
  enabled: true
  connection: work
  missing_ticket: warn
  conformance: true
  on:
    push_passed:  {comment: true, transition: "In Review"}
    push_blocked: {comment: true, transition: "In Progress", labels: [aigit-blocked]}
  create_for_deferred: {project: PROJ}
```

**Honestly:** the Jira adapter was written from Atlassian's documentation and tested against a small Jira stand-in served over real HTTP (it rejects what the real product rejects: ADF vs plain text, the removed `/search` on Cloud, paging, auth headers, rate limits), and against an in-memory fake. It has **not been run against a real Jira**: the first connection may need a detail fixed (a custom field, a workflow with required screens on a transition). The pre-study prompts were exercised with a scripted model, not with a real one, so the quality of its summaries and plans is untested; questions go out as a ticket comment you approve, as a draft you send through your own SMTP server, or as a draft that opens your mail program (`mailto:`). The GUI tab was run in a real browser against the stand-in (desktop width and a 390 px frame: no horizontal scroll, five-item bottom bar, approve → confirm → run wrote only the approved actions); it has not been tried against a real Jira. The same goes for the other five systems (stand-ins only; Linear's field names were never confirmed against the real API). The webhook receiver and the SMTP sending were tried against a real local socket/HTTP server and a real remote, not against Jira's or a mail provider's real behaviour.

## Generated tests (Python, Go, JavaScript, TypeScript, Rust, Java, C#)

`aigit tests generate` asks the model for tests, proves them, and **only proposes** them; nothing enters the project without `aigit tests accept N` (or the «Accetta» button on the GUI page «Test»), and aigit never commits.

```
aigit tests generate --scope staged          # changed functions that no test mentions
aigit tests generate --ticket PROJ-12        # one functional test per acceptance criterion
aigit tests list | show N | accept N | discard N
```

Languages (`testgen.languages`, default all seven): **Python** with pytest; **Go** with `go test` (a `_aigit_test.go` file next to the code, same package, modules fetched never: `GOPROXY=off`); **JavaScript** (`.js/.mjs/.cjs`, only functions the file exports) with Node's built-in runner `node --test`, no packages needed, CommonJS or ES modules as the project uses. Each test is statically filtered (no network, processes, deletions, `eval`: a filter, **not a sandbox**), run in a temporary copy, repaired once on a compile/import error, and for functions the body is emptied (Go: a `panic` first; JS: a `throw`; Python: a `raise`) and the test must then fail, otherwise it is «weak». Python and Go also report how many lines/statements of the function the test runs. **TypeScript** (`.ts/.mts`, only exported functions) runs with Node's own type stripping (`node --test`, Node 22.18 or newer, no compiler): the test imports the source with its `.ts` extension, so a project whose imports have no extension, or that uses enums, namespaces or decorators, ends in `error`. **Rust** writes an integration test in the crate's `tests/` folder (public API only: a `pub fn` of a library crate, the module reachable with `pub mod`) and runs `cargo test --offline`; the mutation puts a `panic!` first. **Java** (public classes and methods) writes a JUnit 5 or 4 class under `src/test/java` (read from your `pom.xml`/Gradle file) and runs it through the project's own Maven or Gradle (`mvn`/`gradle` or the `mvnw`/`gradlew` wrapper) in offline mode; the mutation empties every method of the class. **C#** writes an xUnit, NUnit or MSTest class in the project's existing test project and runs `dotnet test` on it; without a test project it says so and generates nothing. Java and C# use the build you already have and never download anything: if the dependencies are not on the PC the proposal stays `unverified`. Not covered: arrow functions and methods in JS/TS/Go, methods of Rust `impl` blocks, `.tsx`, Kotlin, and functional tests for a ticket mix languages only by picking the language of the first linked file.

- **Targets.** Functions and classes touched by the scope, public, and not already named by any test (`--all-units` lifts that). Languages without a generator are said to be unsupported, not guessed.
- **Every proposal is tried in a temporary copy of the project.** A static filter rejects tests with no assertion, with network, subprocess, `eval` or file removal (it is a filter, **not a sandbox**: the test then runs on your machine, in the copy, with your Python). An import or syntax error is repaired once, showing the error to the model.
- **Coverage.** When `coverage` is installed, the note says how many lines of the function the test executes («copre 4 righe su 4»).
- **Mutation check.** For a function, the test must **fail when the body of the function is emptied**. If it passes anyway it is marked `weak`: it proves nothing about that function and `accept` refuses it without `--force`.
- States: `verified` (passes, and fails on the emptied function) · `passed` (passes; ticket tests have no single function to empty) · `weak` · `failing` (fails on the current code: a real bug or a wrong test, a person decides) · `error` · `unsafe` (never run) · `skipped` (the model says it cannot be tested without a service) · `unverified`.
- It uses the `fix` role of the model registry. The file name is `tests/test_<module>_<function>_aigit.py`, never overwriting an existing file.

## Use it from an AI agent

`aigit skill install` copies a skill (`SKILL.md`) into `~/.claude/skills/aigit-review/`, where Claude Code and compatible agents pick it up (`--dir` installs it elsewhere, `--force` overwrites a modified copy). It tells the agent when to run `aigit`, which commands answer in JSON (`review`, `gate`, `findings`, `mark`, `unmark`, `fix propose|show|apply|discard|list`, `deps`), how to read a finding, and the working order: review, triage, propose a fix, show the diff, apply it only after you agree, review again. The agent does not commit, push or bypass the hook on its own, and applying a fix or marking a finding is left to you. A test parses every command in the skill's table with the real command-line parser, so the skill cannot drift from the tool.

## MCP server

`aigit mcp` is an MCP server on stdio (`pip install aigit-review[mcp]`): an agent starts a review, reads the findings **while they arrive**, one piece of code at a time, and prepares fixes, without parsing a command line. The review runs in a process of its own and survives the client; its state is in `.aigit/runs/`.

```
claude mcp add -s user aigit -- C:\path\to\.venv\Scripts\aigit.exe mcp
```

Long work starts with `review_start`, `search_start` (patterns, orphans), `fixes_start`, `coverage_start`, `tests_start`, and is followed with `progress` and ended with `stop`. To read: `findings`, `gate`, `dependencies`, `orphans`, `patterns`, `fixes`, `show_fix`, `coverage`, `tests`, `lenses`. To prepare and decide: `propose_fix`, `revise_fix`, `reject_fix`, `apply_fix`, `mark_finding`, `accept_test`, `discard_test`. On the command line the same live results come with `aigit review --live FILE` (one JSON line per piece of code), and `--set llm.max_units=500` changes a setting for one review.

Neighbouring functions are reviewed together up to `llm.packet_lines` lines (120; 0 = one function at a time) and all the topics about a piece of code are asked in one question (`llm.lenses_per_call: 0`; 1 = one topic at a time: slower, more notes, more repetitions). The criteria of `reviews.md` always have a question of their own. `llm.workers` reviews several functions at a time when the model's server can answer in parallel, and `llm.json_mode: true` asks the server for a JSON answer (`response_format`), which also keeps a server that stops repeating texts from cutting the JSON. Every question is a conversation of its own with the full instructions and one piece of code, so the size of the project never fills the model's context. The order is fixed: static checks, then the tests (`coverage`, or a ready `coverage json` named in `analyzers.coverage.report`), then the model, which is told what the first two found.

## The review document

Every review writes a Markdown document: what was done, what was found, what changed, what was **not** changed and why (blocking, passable, pre-existing, false positive, accepted risk, deferred). It includes Mermaid diagrams: code dependencies with the severity written in each node (not colour alone), classes and their inheritance (Python, Java, TypeScript/JavaScript, C#, Rust and Go; the import graph itself covers Python, JS/TS and Java), libraries with KEV/EPSS flags, the flow of the review, and the neighbourhood of every blocking problem. `aigit export` renders the diagrams locally (bundled Mermaid and a headless Chrome/Edge) into Markdown with SVG images, a single-file HTML, a PDF, SARIF 2.1.0 (for IDEs and GitHub code scanning), JSON, or a zip of everything.

## What is and is not there

**Working and tested** (120+ automated tests, and the GUI driven end to end in a real Chrome against a running server, 100+ checks: every button checked against the backend call it makes and the files it writes; hook, report and export also exercised end to end on a real repository with a bare remote):
pre-push gate, ticket reading with approved write-back (Jira Cloud and Data Center), Ruff/Bandit/Gitleaks analyzers, dependency audit with persisted state, baseline, false-positive handling, SARIF, review document and exports, LLM stage (triage, lenses, judge, cache, redaction, cloud consent), code graph and context expansion, verified multi-file fixes, `reviews.md` sessions, and the GUI (problems, new review, fixes, libraries, rules, settings, export, compare).

**Not built yet:**
- Nothing from the plan that can be built offline is missing. What is missing needs your accounts or models: a **real model** (prompts of the lenses, criteria, pre-study, implementation and generated tests were only run with scripted models), and a **real Jira, GitHub, GitLab, Linear, Azure DevOps or YouTrack** (stand-ins only; Linear, Azure DevOps and YouTrack are the least certain), a real mail provider, and a real webhook delivery.
- The standalone `aigit.exe` and pipx were tried on Windows only. Generated tests for **Java and C#** were never run through a real Maven, Gradle or xUnit: this PC has neither, so their wiring was tried with a stand-in build tool and the emptied sources were compiled with the real `javac` and `dotnet build`. TypeScript and Rust ran with the real Node 24 and cargo 1.99, with a scripted model.

**Analyzers for other languages, honestly:** `go vet`, Clippy, `dotnet build`, ESLint, **staticcheck, gosec, PMD 7.30 and Semgrep 1.189** were all run for real on this machine, on small projects with known defects, and the findings match what each tool prints (3 and 3 for the Go tools, 7 and 7 for PMD, 2 for Semgrep with a local rules file); the recorded real outputs are test fixtures. That says the parsers and the commands are right, not how well each tool's default rules suit your project. SpotBugs and Checkstyle (which need a build) and Java rules beyond PMD's quickstart set are not covered.

**Honest limits:** the LLM stage has been exercised against a simulated OpenAI-compatible server, not yet against a real model, so confidence thresholds and prompt sizes are untuned. The code graph links references by name and is not a type checker. The PDF export has been validated structurally but its pages have not been inspected by eye.

## License

AI-Review is licensed under the **AI-Review (aigit) Community and Commercial License**, the same terms as the author's TaDaMoo repository (see [LICENSE](../LICENSE)). In short:

- **Free** for individuals (personal, research, hobby, educational use) and for organisations whose consolidated annual gross revenue, affiliates included, is **below USD 10 million**. You may use and modify it internally.
- **Organisations at or above USD 10 million** need a separate written Enterprise Commercial License for any production or operational use (30 days of non-production evaluation are allowed). Contact: a.taini@gmail.com.
- **No managed service:** you may not offer the software, its API or its model-backed features to third parties as a hosted service for a fee without a separate agreement.
- Copies must keep the notices and the complete license text. This is **not** an OSI open-source license; read the file for the exact terms, which are the only ones that count.

Vendored third-party components (React, htm, Mermaid) keep their own licenses: [THIRD_PARTY_LICENSES](../THIRD_PARTY_LICENSES).

## Layout

```
src/aigit/        engine: pipeline, analyzers, deps, llm (gateway, stage, lenses, units, redact),
                  graph, context, fixes, spec, plan, diffview, report, store, hooks, cli
src/aigit/gui/    local server (FastAPI) and the React page (static, vendored React and htm)
src/aigit/lenses/ built-in review lenses (Markdown with a YAML header)
tests/            pytest suite
docs/             task diary and screenshots
```

Requires Python 3.10+, `git`, and for the PDF/SVG export a Chrome or Edge install.
