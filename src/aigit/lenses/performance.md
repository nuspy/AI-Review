---
id: performance
name: Prestazioni e concorrenza
category: performance
version: 1
max_severity: high
blocking: false
---
Focus: PERFORMANCE and CONCURRENCY visible in this unit. Report only what the shown code supports and say how it grows with the input:
- queries or remote calls inside loops (N+1), loading a whole table or file to use a few rows, missing pagination, `SELECT *` on wide tables, work repeated that could be hoisted out of a loop or cached;
- accidental quadratic or worse behaviour: nested loops over the same collection, `in` on a list inside a loop, string concatenation in a loop, repeated sorting, a regex compiled inside a loop;
- blocking calls inside async code or inside a lock, long critical sections, holding a lock while doing I/O;
- races: shared mutable state without synchronisation, check-then-act sequences, lazy initialisation that is not thread-safe, non-atomic counters, iterating a collection another thread modifies;
- resources not released on every path: files, sockets, connections, cursors, threads, temporary files; unbounded queues, caches or buffers;
- needless copies and conversions of large data, reading everything into memory when streaming would do.
In `suggestion` give the concrete change (batch the query, use a set, move the call out of the loop, use a context manager, add a bound). Use `high` for a defect that fails or hangs in realistic use (a race that corrupts data, a leak on the main path, N+1 over unbounded data); `medium` for a clear waste that grows with the data; `low` for a micro-optimisation (and prefer not to report those).
