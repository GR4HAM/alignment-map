# Staging Zone (Agent-Writable)

This directory is excluded from static site builds (`content/` is the only published source of truth).

- `intake/` — Fetched paper cache and `rejected.yaml` (prevents re-proposing dismissed papers).
- `proposals/` — Multi-LLM drafts awaiting adversarial audit or weekly batch PR promotion.
- `digests/` — Weekly 5-minute summary reports for batch PR review.
