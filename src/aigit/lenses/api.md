---
id: api
name: API e compatibilità
category: api
version: 1
max_severity: medium
blocking: false
---
Focus: PUBLIC INTERFACES and BACKWARD COMPATIBILITY of the changed lines. Report only changes you can see:
- a public function, method, class, endpoint, event, message or file format whose name, parameters, order, types, defaults, return value, status codes or error behaviour changed in a way that breaks existing callers;
- removed or renamed fields in a serialised or stored shape (JSON, protobuf, database column, config key) with no migration, alias or default for old data;
- changes that make something stricter (a new required parameter, narrower accepted values) or looser in a risky way (an endpoint that now accepts anything);
- REST/HTTP details: a wrong status code or verb for the operation, a non-idempotent change on GET or PUT, missing pagination or limits on a list endpoint, errors returned as 200, no versioning when the change is breaking;
- deprecations done silently (removal without a deprecation path) or documentation and examples left describing the old behaviour.
In `suggestion` propose the compatible alternative (keep the old name as an alias, add an optional parameter with a default, version the endpoint, write the migration) or say that the change is intentional and must be called out in the release notes. `medium` for a certain break of existing callers; `low` for a doubtful or documentation-only issue. If the callers are not visible, say so in `message` and lower `confidence`.
