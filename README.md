# git-audit

`git-audit` is a read-only auditor for a fleet of Git repositories laid out as
`ROOT/owner/repository`, for example `/home/tom/github/*/*`.

It records immutable protobuf events, builds a disposable SQLite CQRS read
model, and exposes a small allowlisted `git-audit://` process URI catalog. It
never fetches, checks out, commits, pushes, or repairs a repository.

## Install and run

```sh
python -m pip install -e '.[test]'
git-audit audit --root ~/github
git-audit query summary
git-audit query findings --severity SEVERITY_CRITICAL
git-audit query repo subactor/core
git-audit uri 'git-audit://fleet/query/summary'
```

The default state directory is `$XDG_STATE_HOME/git-audit`, or
`~/.local/state/git-audit`. Override it with `--state-dir` or
`GIT_AUDIT_STATE_DIR`.

## Architecture

- Commands change only the auditor's own state. `AuditFleet` observes Git
  repositories and appends `AuditRunStarted`, `RepositoryAudited`, and
  `AuditRunCompleted` protobuf events.
- The length-delimited `events.pb` file is the canonical event store.
- Queries read a rebuildable SQLite projection (`projection.sqlite3`).
- `git-audit rebuild` recreates the projection solely from stored events.
- URI processes are explicit adapters to the same command/query handlers; an
  arbitrary URI can never become a shell command.

Supported URI processes:

```text
git-audit://fleet/audit?root=/home/tom/github
git-audit://fleet/query/summary
git-audit://fleet/query/findings?severity=SEVERITY_WARNING&limit=100
git-audit://repository/<owner>/<repo>/query/report
git-audit://projection/rebuild
```

The audit uses only local Git metadata. Ahead/behind values therefore describe
the locally known upstream refs and do not imply a network refresh.

## Development

```sh
python -m grpc_tools.protoc -Iproto --python_out=src proto/git_audit/v1/audit.proto
scripts/verify
```

The package distribution name is `git-audit`, its Python import is
`git_audit`, and its executable is `git-audit` (which also permits the Git
external-command form `git audit`).
