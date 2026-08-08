# diagit


## AI Cost Tracking

![PyPI](https://img.shields.io/badge/pypi-costs-blue) ![Version](https://img.shields.io/badge/version-0.3.0-blue) ![Python](https://img.shields.io/badge/python-3.11+-blue) ![License](https://img.shields.io/badge/license-Apache--2.0-green)
![AI Cost](https://img.shields.io/badge/AI%20Cost-$0.45-orange) ![Human Time](https://img.shields.io/badge/Human%20Time-1.0h-blue) ![Model](https://img.shields.io/badge/Model-openrouter%2Fqwen%2Fqwen3--coder--next-lightgrey)

- 🤖 **LLM usage:** $0.4500 (3 commits)
- 👤 **Human dev:** ~$100 (1.0h @ $100/h, 30min dedup)

Generated on 2026-08-08 using [openrouter/qwen/qwen3-coder-next](https://openrouter.ai/qwen/qwen3-coder-next)

---



`diagit` is a read-only-by-default auditor for a fleet of Git repositories laid out as
`ROOT/owner/repository`, for example `/home/tom/github/*/*`.

It records immutable protobuf events, builds a disposable SQLite CQRS read
model, and exposes a small allowlisted `diagit://` process URI catalog. It
never fetches, checks out, commits, pushes, or repairs a repository during an
audit. Separate control plans require a digest-bound authority grant and
independent read-back validation.

## Install and run

```sh
python -m pip install -e '.[test]'
diagit audit --root ~/github
diagit query summary
diagit query findings --severity SEVERITY_CRITICAL
diagit query repo subactor/core
diagit uri 'diagit://fleet/query/summary'
diagit remote audit --organization subactor
diagit remote summary --organization subactor
diagit plan governance --organization subactor --output governance.json
diagit onedev status \
  --onedev-password-file /path/to/onedev-admin-password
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
diagit://github/<organization>/audit
diagit://github/<organization>/query/summary
```

## Governed control plans

Remote audit observations can be compiled into the versioned
`diagit.control-plan/v1` JSON DSL. Every executable plan embeds a
`subactor.process-envelope.v2` with all four governed definitions: AQL authority,
transport-independent OQL operations, exact URI processes, and EQL expectations.
A governance plan closes an open pull request
or deletes an extra branch only when the branch head is already contained in
`main`. Unmerged branches are emitted as blockers for Repair/Validator review.

Applying a plan requires a separate mode-0600 `diagit.authority-grant/v1` file.
The grant must name the organization and allowed action kinds, bind the exact
plan SHA-256 digest, identify its approver, and have a future expiry. Execution
is explicit:

```sh
diagit apply governance.json \
  --authority-file authority.json \
  --confirm-apply
```

For code repair, generate a single OneDev handoff action. The instruction is
data, never a command:

```sh
diagit plan repair \
  --repository subactor/core \
  --task-id repair-code \
  --instruction-file repair-instruction.txt \
  --output repair.json
```

Before applying an action, Diagit fails closed unless its AQL actor explicitly
allows the matching OQL operation and the action is bound to exactly one URI
step. After an authorized apply, Diagit sends the complete envelope, canonical
plan digest, grant ID, and approving principal to the existing OneDev Agent
`/tasks/execute` boundary. OneDev independently repeats the AQL/OQL/URI/EQL
checks before materializing a Planfile ticket. OneDev then owns Doctor → Repair
→ Validator, test gates, exact-SHA checks, and publication. A submission receipt
remains `submitted`; only validator evidence can satisfy the terminal EQL.
The referenced `diagit-repair-delegation.pl.aql` decision model is packaged with
the wheel, so the envelope never relies on an unresolved model name.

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
