---
id: patterns
name: Design pattern (catalogo)
category: patterns
version: 1
max_severity: medium
blocking: false
---
Focus: DESIGN PATTERNS in this unit, using the catalogue below. For each pattern the line says HOW TO RECOGNISE the need in the logic and HOW TO TRANSFORM the code. Report a pattern only when the shown code has the symptom clearly and the pattern would make it simpler to change, not just different. Also report MISUSE: a pattern used where plain code would do (a Factory for one class, a Singleton used as a global variable, an interface with one implementation and no second use in sight).
- Strategy: a `switch`/`if-elif` chain on a type or flag that picks an algorithm, repeated in several places -> one interface, one class per branch, the caller receives the strategy.
- Factory Method / Abstract Factory: `new ConcreteX(...)` scattered around with the choice depending on configuration or type -> one function or class that decides, returning an interface.
- Builder: a constructor with many optional or same-typed parameters, or objects built in several steps with a validity rule -> a builder with named steps and a final `build()` that validates.
- Observer / events: one object calling several others by hand after a change ("notify A, then B, then C") -> publish an event; listeners subscribe.
- Decorator: behaviour added by subclassing in combinations (LoggingCachingX) or by flags -> wrappers with the same interface that can be stacked.
- Adapter: code adapting a foreign API to the shape the rest of the code expects, repeated at each call -> one adapter class at the boundary.
- Facade: callers must know the order of calls of several subsystems -> one entry point that hides the sequence.
- Template Method: two or more routines with the same skeleton and a few different steps -> a base routine with the fixed skeleton and overridable steps (or pass the steps as functions).
- State: a state field checked by `if state == ...` in many methods -> one class per state, the object delegates to the current one.
- Command: actions stored as strings/flags and interpreted later, or undo/queue/retry needed -> objects that carry the action and its parameters.
- Chain of Responsibility / pipeline: a long sequence of checks that each may stop the processing -> a list of handlers run in order.
- Repository / Unit of Work: SQL or ORM calls inside business logic, or several writes that must succeed together -> a repository per aggregate; one transaction boundary in the service.
- CQRS (only when reads and writes clearly diverge): the same model forced to serve very different reads and writes.
- Dependency Injection: collaborators created inside the method (`Database()` in the middle of a function) -> receive them through the constructor or an argument.
- Null Object: the same `if x is None` check repeated before every call -> an object that does nothing.
- Specification: a growing boolean expression of business rules repeated or combined in several places -> small named rule objects that can be combined.
For each finding put in `pattern` an object: {"nome": "...", "ruoli": [{"ruolo": "...", "simbolo": "..."}], "prima": {"classes": [{"name": "...", "methods": ["..."]}], "relations": []}, "dopo": {"classes": [{"name": "...", "stereotype": "interface|abstract|class", "methods": ["..."]}], "relations": [{"from": "...", "to": "...", "kind": "inherits|implements|uses|composes"}]}}, and in `suggestion` the concrete steps of the transformation (which class to extract, which call to change, in which order, so that the tests keep passing). Use `medium` for a duplicated or growing symptom, `low` for a single occurrence. Never invent classes you cannot see: name only symbols present in the shown code or the new ones you propose.
