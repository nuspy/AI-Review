# Languages

There is one centre. What is checked, in which order, how a false alarm is told from a true one, what a correction must not make worse, what the code is for: these questions are the same for every language and the code that asks them never names one. The model answers them on the code it reads.

Only the craft changes from one language to another, and it lives in `src/aigit/languages/`:

| | |
|---|---|
| `base.py` | reads functions, parameters, calls, imports and names from the tree-sitter grammar; compares two versions; finds the code of a library |
| `table.py` | one entry for each language: its extensions, the names of the nodes in its grammar, where its libraries are, what a test file is called |
| `python.py` | Python, read with `ast`, which knows more than the grammar |

`testgen.langs()` says how a test is written and run.

| Language | Read, checked | Tests and proofs | Code of the libraries |
|---|---|---|---|
| Python | yes | pytest | the environment of the project |
| JavaScript | yes | node; a page script in a small page | `node_modules` |
| TypeScript | yes | node | `node_modules` |
| Go | yes | `go test` | `vendor`, the module cache, the standard library |
| Rust | yes | `cargo test` | the cargo registry, by `Cargo.lock` |
| Java, Kotlin | yes | Maven or Gradle of the project | no (they are compiled) |
| C# | yes | `dotnet test` | no (they are compiled) |
| C, C++, CUDA | yes | one program built with clang or gcc; not for CUDA files | headers under `include`, `third_party`, `external`, `vendor`, `deps` |
| PHP | yes | a script with `assert` | `vendor`, by composer |
| Ruby | yes | minitest | the gems |

When the tool of a language is not on the computer the proof is not written, and the correction says why. The PHP, Ruby and Kotlin runners have been written without those tools at hand: they are not tried.

**Add a language.** Install its grammar, add an entry to `table.py` and one to `testgen.langs()` (`testlangs_rest.py` when a test is a single file), then a line to `CODE` in `tests/test_languages.py`: the same checks run on it as on all the others.
