# Research event payloads keep their stored JSON shape

Lookups and searches are written to the event log as JSON payloads, and ended calls are re-graded from those stored events with no migration step. When research payloads get typed records, the records serialize to exactly the existing keys and nesting (including compare's `lines` and `pharmacy` rows, and the copy inside evidence pins). We chose this over versioning the event schema with migrations because the log is the evidence trail: an old session must replay to the same findings, and a shape change would need a migration plus a regrade of every stored session to prove it changed nothing.

## Consequences

A new key can be added only as optional, and existing keys can't be renamed. A real reshape needs an event schema version first.
