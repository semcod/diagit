# AUDIT

## Purpose

Observe a bounded Git repository fleet and append the resulting Protobuf audit events.

## Syntax

`COMMAND AUDIT ROOT "<path>" WORKERS <1..64> REGISTRIES <true|false>`

## Inputs

An authority-bounded root, worker count, and explicit registry-network flag.

## Outputs

A completed or failed audit-run report; the event log and SQLite projection are updated.

## Errors

`DIAGIT-REQUEST-INVALID`, `DIAGIT-ROOT-ESCAPE`, or `DIAGIT-EVENT-INTEGRITY`.

## Examples

`COMMAND AUDIT ROOT "/home/tom/github" WORKERS 16 REGISTRIES false`
