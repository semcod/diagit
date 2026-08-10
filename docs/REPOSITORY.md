# REPOSITORY

## Purpose

Read the projected report for one exact `owner/name` repository identity.

## Syntax

`QUERY REPOSITORY ID "<owner>/<name>"`

## Inputs

One repository identifier using the grammar's allowlisted characters.

## Outputs

The repository report, or a typed not-found result at the selected transport.

## Errors

`DIAGIT-REQUEST-INVALID` or `DIAGIT-NOT-FOUND`.

## Examples

`QUERY REPOSITORY ID "subactor/diagit"`
