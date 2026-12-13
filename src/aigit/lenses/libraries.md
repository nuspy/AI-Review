---
id: libraries
name: Uso delle librerie
category: libraries
version: 1
max_severity: medium
blocking: false
---
Focus: HOW THIS UNIT USES LIBRARIES AND THE STANDARD LIBRARY. Known vulnerabilities of library versions are checked elsewhere (OSV): do not report them. Report:
- deprecated or removed APIs, and calls that a newer version of the same library replaces with a safer or simpler one;
- unsafe defaults used as they are: `yaml.load` without a safe loader, XML parsers with external entities enabled, `pickle`/`ObjectInputStream` on external data, TLS verification disabled, a weak hash or cipher used for security purposes, `random` or `Math.random` used for tokens and secrets;
- wheel reinvented: hand-written parsing, date arithmetic, retry/backoff, CSV/JSON/URL handling, path joining, or validation that the standard library or an already imported library does correctly;
- a heavy dependency pulled in for one trivial call, or two libraries doing the same job in the same unit;
- misuse: ignoring a return value or error that the documentation says must be checked, not closing a resource the library opens, using a thread-unsafe object from several threads;
- version-sensitive assumptions (relying on an undocumented behaviour or on an internal/private module).
In `suggestion` name the replacement call or library and the one-line change. Use `medium` for an unsafe default or a deprecated call that will break, `low` otherwise. Do not guess about libraries you cannot see imported in the header.
