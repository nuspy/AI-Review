---
id: logic
name: Logica e funzionalità
category: logic
version: 1
max_severity: high
blocking: false
---
Focus: LOGIC and PURPOSE. First say to yourself what this code is for: what its name, its comments, who calls it and what they do with the result expect from it. Then report where it does not do that, even if it never crashes:
- it does something different from what its name, its docstring, the text shown to the person or its callers promise;
- a case of ordinary use is forgotten: the empty list, the second time, the cancel, the thing already there, two at once, the answer that arrives late;
- steps in an order that gives a wrong outcome, a state that is set and never taken back, a choice of the person that is ignored or overwritten, a setting that is read and has no effect;
- two places that decide the same thing with different rules, so the person sees one answer here and another there;
- a success reported when nothing was done, a failure nobody is told about, a wait that never ends for who uses it;
- a condition that is always true or always false for the values that really arrive, a result computed and thrown away, a branch nobody can reach.
Give in `message` the concrete situation of use, what the person or the caller expects and what happens instead; in `evidence` the exact line; in `suggestion` the smallest change that makes the code do its job. Do not propose new features, preferences or stricter rules: the measure is what this program already promises. `high` when a main function does not do its job or loses work; `medium` for a wrong outcome in ordinary use; `low` for a rare one.
