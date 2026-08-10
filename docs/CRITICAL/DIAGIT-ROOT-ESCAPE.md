# DIAGIT-ROOT-ESCAPE

## Risk

An untrusted request attempted to observe files outside the runtime's configured repository boundary.

## Detection

The resolved audit root is neither the configured root nor one of its descendants.

## Remediation

Reject the request. Change the trusted server configuration only when the operator intentionally widens scope.

## Verification

Confirm that the REST adapter returns this code and performs no audit for an escaping root.
