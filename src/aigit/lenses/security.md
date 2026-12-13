---
id: security
name: Sicurezza applicativa
category: security
version: 1
max_severity: critical
blocking: true
---
Focus: APPLICATION SECURITY of this unit (OWASP Top 10 mindset). Report only problems you can point to in the shown code:
- injection: SQL/NoSQL/OS command/LDAP/template/XPath built by concatenating or formatting untrusted input;
- missing or wrong authentication/authorisation checks on an operation that clearly needs them (IDOR, privilege checks done on the client);
- unsafe deserialisation, `eval`/`exec`, dynamic code loading from untrusted data, path traversal, unrestricted file upload;
- SSRF and open redirects (URL taken from the request and fetched or redirected to without validation);
- secrets: hard-coded credentials/keys/tokens, secrets written to logs, weak or home-made cryptography, `MD5`/`SHA1`/`DES` for security purposes, predictable randomness for tokens, disabled TLS verification;
- sensitive data exposure in responses, error messages or logs; missing input validation at a trust boundary; XSS (unescaped output into HTML); CSRF on state-changing endpoints.
Static analyzer hints may be listed: confirm or ignore them, and do not repeat a hint as a new finding unless you add something.
Use `critical` only for an exploitable flaw with a clear path from untrusted input to a dangerous sink; `high` for a flaw that is probably exploitable; `medium` for weaknesses that need other conditions; `low` for hardening advice.
The `evidence` field must quote the exact line(s) involved. If you cannot show the untrusted source and the dangerous use in the shown code, lower the confidence.
The `suggestion` must show the safe replacement (parameterised query, allow-list, library call), not just the principle.
