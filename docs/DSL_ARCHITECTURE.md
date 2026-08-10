# Diagit DSL architecture

## Scope

The canonical request language is `subactor.diagit.request` and its source of
truth is `src/diagit/grammars/diagit-request.v1.gbnf`. It is a bounded adapter
over Diagit's existing application messages; it is not a second implementation
of audit semantics.

## CQRS boundary

`COMMAND` statements dispatch only application commands (`AuditFleet` and
`RebuildProjection`). `QUERY` statements dispatch only read-model queries
(`FleetSummary`, `Findings`, and `RepositoryReport`). CLI, interactive shell,
process URI, and REST adapters converge on these same messages.

Commands may append audit events or rebuild local state. Queries never append
events. Remote GitHub control plans and OneDev delegation are deliberately not
part of the GBNF request catalog.

## Event-sourcing and Protobuf boundary

`events.pb` is the canonical append-only audit log. Each length-delimited
`diagit.v1.AuditEvent` has a contiguous sequence. Version 2 events include the
SHA-256 digest of the preceding event and their own deterministic Protobuf
digest. Version 1 history remains readable and the first version 2 event binds
that legacy prefix into the chain.

SQLite is a disposable query projection and can be rebuilt solely from the
event log. GBNF defines requests; Protobuf defines stored audit events. Neither
artifact silently redefines the other.

## Authority boundary

The DSL is a controlled-effects language with propose-only model authority.
The document never carries credentials or grants. The invoking OS process is
the authority for CLI and shell use. The REST adapter additionally requires a
loopback bind and confines every audit root to its configured filesystem root.
Arbitrary shell commands, arbitrary URIs, Git publication, and remote control
actions are absent from the grammar.

## Interfaces

- `diagit dsl` accepts exactly one fenced GBNF statement.
- `diagit shell` is a human-friendly REPL over the same parser and dispatcher.
- `diagit serve` exposes loopback-only `/v1/commands`, `/v1/queries`, and
  `/v1/dsl` endpoints.
- `diagit grammar` and `GET /v1/grammar` expose the exact packaged grammar.

REST is a transport binding. It does not alter CQRS messages, event semantics,
error codes, or model authority.

## Wellmanifest conformance

`dsl-manifest.json` binds the grammar, parser, storage contract, examples, and
help pages by SHA-256. Every public command uses an uppercase page under
`docs/`; ordinary errors use `docs/ERROR/`; critical integrity or boundary
failures use `docs/CRITICAL/`.

`scripts/verify-dsl` resolves a pinned-compatible local checkout of
`wellmanifest/dsl`, validates the manifest and changed-file ownership, runs the
deterministic security producer, and applies the publication gate. The same
script is callable from local OneDev, a pre-push hook, or hosted CI.
