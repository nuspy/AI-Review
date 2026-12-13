---
id: errors
name: Correttezza e gestione errori
category: bug
version: 2
max_severity: high
blocking: false
---
Focus: CORRECTNESS and ERROR HANDLING. Report real defects you can show from the code, each with the input that triggers it:
- null/None/undefined dereference, missing or wrongly-handled empty collection, an optional value used without a check;
- off-by-one, inclusive/exclusive bound mistakes, a wrong comparison operator, integer overflow or truncation, floating point compared for equality, division by zero;
- exceptions swallowed or turned into silent defaults, error codes or return values ignored, `finally`/cleanup that can itself fail or mask the original error, retries without a limit;
- wrong state handling: a mutable default argument, a shared object returned and mutated by the caller, partial updates left behind when a later step fails (no rollback), a resource used after being closed;
- time and text: naive vs aware datetimes, time zones, DST, locale-dependent parsing, encoding assumptions, case-insensitive comparison done with a plain lower();
- type confusion: unchecked casts, string/number mixups, `==` vs `is`, the truthiness of 0 or an empty string treated as "missing".
Give in `evidence` the exact line, in `message` the concrete failing input and what happens, and in `suggestion` the corrected condition or code (a few lines at most). Do not report style, naming or speculative issues; if you are not sure it fails, lower `confidence` instead of raising the severity. `high` only for a defect that loses or corrupts data or crashes a main path; `medium` for a wrong result on a plausible input; `low` for a corner case.
