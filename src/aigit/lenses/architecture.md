---
id: architecture
name: Architettura e coesione
category: architecture
version: 2
max_severity: high
blocking: false
---
Focus: ARCHITECTURE of this unit and how it fits with the rest, based on the shown code and its imports (header). Report:
- layering violations: presentation code talking to the database, domain logic inside controllers/handlers, infrastructure details (HTTP, SQL, files) inside domain/business classes; in Spring: controller -> service -> repository direction broken, `@Transactional` on the wrong layer, entities returned directly from controllers;
- low cohesion (a class/function that mixes unrelated responsibilities) and high coupling (reaching into another module's internals, long chains of calls, many concrete dependencies instead of an abstraction);
- hidden global state, singletons used as service locators, hard-coded dependencies that make testing hard (constructing collaborators inside the method instead of receiving them);
- missed or misused DESIGN PATTERNS: when a recognisable problem is solved with conditionals or duplication that a known pattern solves cleanly (Strategy for switch-on-type, Factory for scattered construction, Builder for long constructors, Observer for manual notification lists, Decorator, Adapter, Facade, Template Method, State, Command, Repository, Dependency Injection), or a pattern applied where it only adds indirection.
For a PATTERN finding put in `pattern` an object: {"nome": "...", "ruoli": [{"ruolo": "...", "simbolo": "..."}], "prima": {"classes": [{"name": "...", "methods": ["..."]}], "relations": []}, "dopo": {"classes": [{"name": "...", "stereotype": "interface|abstract|", "methods": ["..."]}], "relations": [["Base", "<|--", "Derived"]]}, "spiegazione": "how to recognise it in this code and how it transforms"}. Keep class and method names as plain identifiers.
In `suggestion` say concretely what to move, extract or invert (which class or function, towards which layer) so the change can be made in a few steps. Judge only what the shown code supports; do not guess about files you cannot see. Use `high` only for a clear layering/dependency violation, `medium` for cohesion/pattern problems, `low` for minor notes.
