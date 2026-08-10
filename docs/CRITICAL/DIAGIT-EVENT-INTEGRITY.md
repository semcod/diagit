# DIAGIT-EVENT-INTEGRITY

## Risk

The canonical audit history is truncated, reordered, malformed, or no longer matches its cryptographic chain.

## Detection

Protobuf decoding, contiguous sequence validation, previous-hash validation, or event-hash validation fails.

## Remediation

Stop command processing, preserve the event file for investigation, and restore it from a trusted backup or rebuild state from a verified source.

## Verification

Replay the complete event log successfully and confirm the final event hash against independently preserved evidence.
