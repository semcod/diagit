# diagit


## AI Cost Tracking

![PyPI](https://img.shields.io/badge/pypi-costs-blue) ![Version](https://img.shields.io/badge/version-0.1.1-blue) ![Python](https://img.shields.io/badge/python-3.9+-blue) ![License](https://img.shields.io/badge/license-Apache--2.0-green)
![AI Cost](https://img.shields.io/badge/AI%20Cost-$0.45-orange) ![Human Time](https://img.shields.io/badge/Human%20Time-1.0h-blue) ![Model](https://img.shields.io/badge/Model-openrouter%2Fqwen%2Fqwen3--coder--next-lightgrey)

- 🤖 **LLM usage:** $0.4500 (3 commits)
- 👤 **Human dev:** ~$100 (1.0h @ $100/h, 30min dedup)

Generated on 2026-08-08 using [openrouter/qwen/qwen3-coder-next](https://openrouter.ai/qwen/qwen3-coder-next)

---



`diagit` is a read-only auditor for a fleet of Git repositories laid out as
`ROOT/owner/repository`, for example `/home/tom/github/*/*`.

It records immutable protobuf events, builds a disposable SQLite CQRS read
model, and exposes a small allowlisted `diagit://` process URI catalog. It
never fetches, checks out, commits, pushes, or repairs a repository.

## Install and run

```sh
python -m pip install -e '.[test]'
diagit audit --root ~/github
diagit query summary
diagit query findings --severity SEVERITY_CRITICAL
diagit query repo subactor/core
diagit uri 'diagit://fleet/query/summary'
```

The default state directory is `$XDG_STATE_HOME/diagit`, or
`~/.local/state/diagit`. Override it with `--state-dir` or
`DIAGIT_STATE_DIR`.

## Architecture

- Commands change only the auditor's own state. `AuditFleet` observes Git
  repositories and appends `AuditRunStarted`, `RepositoryAudited`, and
  `AuditRunCompleted` protobuf events.
- The length-delimited `events.pb` file is the canonical event store.
- Queries read a rebuildable SQLite projection (`projection.sqlite3`).
- `diagit rebuild` recreates the projection solely from stored events.
- URI processes are explicit adapters to the same command/query handlers; an
  arbitrary URI can never become a shell command.

Supported URI processes:

```text
diagit://fleet/audit?root=/home/tom/github
diagit://fleet/query/summary
diagit://fleet/query/findings?severity=SEVERITY_WARNING&limit=100
diagit://repository/<owner>/<repo>/query/report
diagit://projection/rebuild
```

The audit uses only local Git metadata. Ahead/behind values therefore describe
the locally known upstream refs and do not imply a network refresh.

## Development

```sh
python -m grpc_tools.protoc -Iproto --python_out=src proto/diagit/v1/audit.proto
scripts/verify
```

The package distribution name is `diagit`, its Python import is
`diagit`, and its executable is `diagit` (which also permits the Git
external-command form `git diagit`).


## License

Licensed under Apache-2.0.
