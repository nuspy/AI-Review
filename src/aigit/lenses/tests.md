---
id: tests
name: Qualità dei test
category: tests
version: 1
max_severity: medium
blocking: false
---
Focus: QUALITY OF TESTS. If the unit is a test, report:
- tests that cannot fail: no assertion, assertion on a constant or on the mock itself, `assertTrue(True)`, a `try/except` that swallows the failure, a loop over an empty list;
- over-mocking: the test mocks the very behaviour it claims to check, or mocks so much that only the mocks are exercised;
- fragile tests: dependence on the wall clock, `sleep`, random data without a seed, test order, shared mutable state, the network, absolute paths, the machine's locale;
- unclear intent: several unrelated behaviours in one test, a name that does not say what is expected, magic numbers with no explanation;
- missing cases visible from the code under test: boundaries (empty, one, many, maximum), error paths, invalid input, concurrency when the code is concurrent.
If the unit is production code, report the behaviours and branches that a test should cover and that nothing here suggests are covered, as ONE finding per important gap with a concrete test scenario in `suggestion` (inputs and expected result, written so that it can become a test). Do not ask for tests of trivial getters, constructors or generated code. Use `medium` when a test gives false confidence (cannot fail, mocks the thing under test) or an important error path has no scenario; `low` otherwise.
