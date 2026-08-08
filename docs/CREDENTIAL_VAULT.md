# Diagit and the Subactor Credential Vault

Remote GitHub operations normally reuse `gh auth`. To lease the provider token
from the Subactor Vault instead, install the sibling Python client and configure
only references to the service boundary:

```sh
python -m pip install -e ../credential-vault
export DIAGIT_VAULT_URL=http://127.0.0.1:8130
export DIAGIT_VAULT_SERVICE_TOKEN_FILE=/run/secrets/browser-agent-service-token
export DIAGIT_GITHUB_VAULT_ENTRY_ID=github-cli-runtime
```

The service token file must have mode `0600`. Diagit requests one origin-bound,
30-second lease as `bot:diagit`, caches it for at most 20 seconds, injects it
only as `GH_TOKEN` into the `gh` child process, and never serializes it into its
protobuf event store, SQLite projection, plan, receipt, or log.

If `DIAGIT_VAULT_URL` is absent, behavior is unchanged and Diagit uses the
existing authenticated `gh` session. If Vault is configured but its client,
token file, entry, or service is unavailable, the operation fails closed.
