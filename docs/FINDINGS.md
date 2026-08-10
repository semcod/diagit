# FINDINGS

## Purpose

Read a stable page of projected findings with optional code and severity filters.

## Syntax

`QUERY FINDINGS CODE "<code-or-*>" SEVERITY "<severity-or-*>" LIMIT <1..1000> OFFSET <0..10000000>`

## Inputs

Exact filters, a bounded page size, and a zero-based offset.

## Outputs

A deterministically ordered JSON array. Callers paginate until a page is shorter than `LIMIT`.

## Errors

`DIAGIT-REQUEST-INVALID`.

## Examples

`QUERY FINDINGS CODE "DIRTY_WORKTREE" SEVERITY "*" LIMIT 1000 OFFSET 0`
