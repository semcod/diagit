# REBUILD

## Purpose

Recreate the disposable SQLite CQRS projection from the canonical Protobuf event log.

## Syntax

`COMMAND REBUILD`

## Inputs

No DSL fields; the configured Diagit state directory is supplied by the trusted runtime.

## Outputs

A projection rebuild report containing the replayed event count.

## Errors

`DIAGIT-REQUEST-INVALID` or `DIAGIT-EVENT-INTEGRITY`.

## Examples

`COMMAND REBUILD`
