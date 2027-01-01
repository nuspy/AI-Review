# AGENTS.md

aigit-review is a local quality gate for git repositories: `src/aigit/` (Python), `src/aigit/gui/static/` (React without a build step), tests in `tests/`.

- **Four ways in, always together.** Every function added, changed or removed is in the same change in the command line (`cli.py`), the MCP server (`mcp_server.py`), the skill (`skill/SKILL.md`) and the GUI (`gui/`). They call the same module underneath: none of them holds logic of its own. After a change of the skill, install it again (`aigit skill install`).
- **Long work** goes through `runs.py`: a process of its own, followed the same way from a page and from an agent.
- **Nothing is written to the project, sent or accepted without the person's yes.** Proposals wait; a proposal overtaken by the code says so by itself.
- **No false calm.** A tool that did not run, a question that was not asked and a limit that was reached are always reported.
- Comments and texts of the page are in Italian, README and skill in English. Comments say what and why, briefly, without history.
- README is for people: simple, one picture per function. Details go in `docs/reference.md`.
- The page works from 360 px up: no sideways scroll, targets of 48 px, at most five entries in the bottom bar.
- Tests: `python -m pytest`. Every new function comes with one; a test goes away only with its function.
