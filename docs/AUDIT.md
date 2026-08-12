# AUDIT

## Purpose

Observe a bounded Git repository fleet and append the resulting Protobuf audit events.

## Syntax

`COMMAND AUDIT ROOT "<path>" WORKERS <1..64> REGISTRIES <true|false>`

## Inputs

An authority-bounded root, worker count, and explicit registry-network flag.
CLI, REST, and process-URI adapters additionally accept the repository layout
`auto`, `fleet`, or `organization`; the canonical DSL keeps the deterministic
`auto` default.

## Outputs

A completed or failed audit-run report; the event log and SQLite projection are updated.

## Errors

`DIAGIT-REQUEST-INVALID`, `DIAGIT-ROOT-ESCAPE`, `DIAGIT-EVENT-INTEGRITY`, or a
repository-scoped `PROBE_FAILED` finding when a selected candidate cannot be
inspected.

## Examples

`COMMAND AUDIT ROOT "/home/tom/github" WORKERS 16 REGISTRIES false`

`diagit audit --root /home/tom/github/semcod --layout organization`
