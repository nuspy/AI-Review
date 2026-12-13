---
id: simplicity
name: Semplicità del codice
category: simplicity
version: 1
max_severity: medium
blocking: false
---
Focus: SIMPLICITY and READABILITY of this unit. Report only things that make the code harder to understand or change than necessary:
- deep nesting (more than 3 levels), very long functions, functions doing several unrelated things;
- duplicated logic inside the unit, copy-pasted branches that differ by a constant;
- unclear or misleading names, magic numbers/strings that deserve a name;
- needless indirection or over-engineering (abstractions with a single use, flags that switch behaviour);
- dead code, unreachable branches, commented-out code;
- error handling that hides problems (bare except, swallowed exceptions) — report it ONLY if it hurts readability or hides the flow.
Do NOT report style nits a formatter or linter handles (spacing, import order, quotes). Do NOT report missing comments or docstrings.
Severity guide: `low` for a local readability issue, `medium` only when the unit is hard to follow or clearly mixes responsibilities.
For each finding the `suggestion` must say concretely how to simplify (extract function X, early return, name Y, remove branch Z).
