# Corrections

Back to the [reference](reference.md).

## How far a piece of code reaches

A problem, and its correction, rarely end where they are. `aigit reach FILE:LINE` lists:

- who uses it, and who uses those;
- who reads the state it writes (`self.rows`, `this.rows`);
- who writes the same name inside a string: a route, a field, an event. This crosses the languages: a field returned by a Python server and read by a web page is one agreement.

Names that only look the same (`list(...)`, a method of another class, a local variable) are left out. The model sees this list in all three moments: when it looks for problems, when it judges them, when it writes a change. In the GUI it is «Fin dove arriva» on each problem; `llm.context.reach` is how many places it is told.

## Two levels of attention

The first reading looks at a piece of code and says everything it sees. What it says is a claim, and about half are wrong. So:

1. **Wide.** One question about a piece of code, with every lens: what could be wrong here?
2. **One at a time.** Each claim gets a question of its own (`llm.focus`, from `llm.judge_from` up). The model starts from the exact line and widens: one concrete case followed from who starts it to what comes out; who uses the code; what the code is *for*, from its names, its callers, the documentation and the tests that name it and the commits that wrote it. It answers with the purpose, the case, what the person sees, the same mistake in other places, and what a correction must keep. If the problem is real but was described badly, it says it better. It also says what a correction would bring and how big it is: a few lines, a wider work, or nothing to gain. A small true remark with nothing to gain is set aside with that reason. It sees `llm.focus_lines` lines around the point and asks for the rest by name (`llm.focus_rounds`). With `llm.focus: false` the claims of a piece are judged together in front of the whole file: fewer questions, less attention.

The code of the library functions called near the line, as they are installed for the project, is shown with the question, so what they return is read and not remembered (from the environment of the project, `node_modules`, the Go module cache or `vendor`, the cargo registry, composer, the gems; `llm.libraries_of` adds other Pythons to look in). When the answer rests on something outside the project (the layout of a system structure, the format of a file somebody else writes, what a library raises), the model asks it as a neutral question to a fresh conversation that sees neither the code nor the claim, and judges again with that answer. If the answer is not sure, the problem is uncertain. The fact stays written with the problem, because only a person can check it; a correction that rests on one is not ticked by itself in the corrections in bulk.

Running without an error is not enough: code that gives the wrong outcome for its purpose is a defect, and the lens `logic` looks for exactly that. Small is not false: a true, hardly noticeable problem stays, with severity `info` or `low`.

What the check found goes to who writes the correction and to who verifies it. `aigit reread` does the second level for findings nobody has judged yet (`--min-severity`, `--file`, `--problem`, `--limit`, `--again`). Those set aside do not block and do not come back; the GUI shows them with the tick above the list.

## Fixes that are tested before you see them

`aigit fix all` writes one for every open problem, several at a time (`fixes.workers`). When aigit learns a new check, the proposals made before it are tried again and written again if they do not pass. What the model reported and nobody has checked alone yet is checked first (`fixes.read_first`), so that false alarms do not get a correction. Three kinds are left to you and counted: the uncertain ones, those that rest on a fact outside the project, and those that need a wide work, such as splitting a function (`--wide` takes them too). A fix that passes every check joins the corrections in bulk, already ticked.

```
aigit fix propose <fingerprint>     # the model proposes a change, possibly across several files
aigit fix show <id>                 # explanation, checks, unified diff
aigit fix apply <id>                # writes it, as one commit on aigit's branch (-m for your own title)
aigit fix apply <id> --no-commit    # only writes the files
aigit commits list                  # the commits aigit made
aigit commits undo <commit>         # takes one of them back
```

The model answers with search-and-replace edits (`old` → `new`) that must match **exactly once** in files it was shown, which makes them far more reliable than free-form patches. Nothing touches your project until `apply`. Before that, the proposal is tried in a temporary copy:

| Check | Meaning |
|---|---|
| syntax | tree-sitter / `compile` on every changed file |
| problem resolved | the same analyzer no longer reports it (for model findings, a second opinion) |
| no new problems | the analyzers find nothing new of medium severity or more |
| new functions | the system and library functions the change starts to use: do they work there, with that argument, on the systems the program runs on (`fixes.systems`; empty = this computer)? Tests with fake parts do not see it. (`fixes.new_calls`) |
| purpose of the old lines | somebody who knows neither the problem nor the change explains what the lines it replaces are there for, with the code of the libraries they call and the other files, in any language, that name the same values. A change that takes that purpose away does not pass (`fixes.blind`) |
| what gets worse | one question on the ways a change that solves its problem does harm elsewhere: a value no longer kept, work done twice or without end, a limit or a refusal nobody asked for, a lock let go, a reader that gets another value, an answer thrown away, something written by hand that is erased, a limit that held for each item and now holds for all together, a rule of a tool that is not as the change says. Whoever answers sees the functions the changed lines call and who reads the values, and must bring a concrete case; a second question, with the problem in front, tells the harm from the repair itself. When the old code seems to want the old outcome the change is not "proved": a person looks at it. The same goes for a change of a rule that belongs to the owner: who or what is allowed, refused or asked first, or another key, account, server or model used in place of a missing one; for a harm seen without being sure of it; and for a change that rests on a rule of an external service (`fixes.worse`) |
| tidy | read from the code, without the model: a condition that always picks the same branch, an import in a loop or in the middle of the file, a value kept through `globals()` |
| names still in use | read from the code, without the model: a name the change takes away and that the same file or another one still uses stops it |
| tests | the test files that concern the changed files, first those that name the changed functions or the functions that read a changed value (`fixes.related_tests`) run with the tool of their language; a failure counts only if they passed before |
| who uses it | the places that use what changed. First without the model: calls that no longer fit the parameters. Then the model looks at each place with the change in front of it and says what goes wrong there (`fixes.impact`, `fixes.impact_places`) |
| problem shown | for a wrong result: the model writes a test, with the tools of the language of the code ([languages](languages.md)), that must fail on the code of today and pass with the change; it waits among the proposed tests |

Everything happens in a copy of the project with its own user folders, kept ready between one change and the next. When a check fails the model is told which one and writes the change again (`fixes.repairs`, twice); if, while writing the test, it sees that the problem cannot happen, no change is proposed and the reason stays with the finding. When the broken place is somewhere else, its code joins the question and the new change covers it too.

The result is `verified`, `partial` (nothing breaks, but a check could not run or one of the problems stays), `unverified` or `failed` (it breaks something or solves nothing). A change for several problems says which ones it solves; the others stay open after it is applied. `failed` and `unverified` need `--force` to apply.

- **Joined.** Problems in the same function, or within `fixes.join_gap` lines, get one change, up to `fixes.join_max_lines` lines and `fixes.join_max_problems` problems; beyond that they are queued one after the other.
- **Revised.** `aigit fix revise <id> --say "…"` writes it again on the code of today with what you said, added to what you said before; `--without <fingerprint>` leaves a problem out. `aigit fix discard <id> --why "…"` refuses it.
- **State.** Every change keeps the text of the files it was made for. At each reading it is compared with the code of today: `proposed` (still fits, also if the lines moved), `partial`, `stale` (must be made again), `obsolete` (the problem is gone), `applied`, `discarded`, `replaced`. After an accepted change the stale ones are made again (`fixes.redo`).
- **All at once.** `aigit fix all [--min-severity medium]` prepares a change for every open problem; it is also the fourth level of a review (`--steps fixes`).

## Commits on a branch of their own

What you accept goes on a separate branch, `aigit/<date>` (`fixes.commit_branch`; empty = the branch you are on), created from where you are. Your branch does not move: you look, then merge what you like. If your branch has moved on, the next corrections start a new one from there.

- **One commit, one change.** Each change of the model is a commit with only its files: the title says what changes, in the style of your project, and the text says why. The corrections of a lint rule are one commit; a rule that touches more than `fixes.commit_files` files is split by folder.
- **Yours stays out.** A file with changes you have not committed stops the operation before anything is written. What you had staged stays staged.
- **Taking one back.** `aigit commits undo` (page «Commit») makes another commit that brings the code back, and the problems it solved are open again. If later commits changed the same lines it says which ones, and nothing changes.

`fixes.commit: false` turns all this off: changes are only written to your files.

## Corrections in bulk

`aigit bulk find [--scope …]` collects what can be applied in one go, each with a tick:

- **formal**: corrections a tool computes and declares safe (Ruff, the project's ESLint, Clippy); `bulk.ruff_rules` adds rules only for this, for example `UP,I`;
- **proved**: the model's changes with verification `verified`.

The whole set is written in a copy of the project and the tests that name the touched files run there (`bulk.tests`: `related`, `all`, `never`; `bulk.pytest_args: ["-n", "7"]` to run them in parallel). If a test breaks, aigit finds which correction did it, takes its tick away and says why; a test that failed before blames nobody. `aigit bulk list` shows them, `aigit bulk off F401` or `on 12` moves the ticks (number, rule or file), `aigit bulk apply` writes every ticked one and commits them as said above. Those left without a tick are remembered. If a file changed since the trial nothing is written: search again.
