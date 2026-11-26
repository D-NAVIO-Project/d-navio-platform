# Contributing

## Workflow

1. Create a branch from `main`.
2. Make focused changes, and keep the documentation in step with them.
3. Commit with clear messages.
4. Open a pull request to `main` and wait for the Validate checks to pass.
5. Merge with **Create a merge commit**, so the branch's commits stay visible
   in `main`'s history.

**Merging to `main` deploys the platform**, to dev and then to pilot. Merge
only when that is intended, and check the Deploy run afterwards.

## Branch Naming

`<type>/<short-topic>`, in lowercase with hyphens:

| Type | For | Example |
|---|---|---|
| `feat/` | New capability | `feat/platform-gateway` |
| `fix/` | Bug fix | `fix/kafka-memory-limit` |
| `docs/` | Documentation only | `docs/install-guide` |
| `chore/` | Housekeeping, no behaviour change | `chore/repo-tidy-up` |

Delete the branch after it is merged.

## Commit Messages

A short summary line in the imperative, optionally prefixed with the type, then
a blank line and the why, if it is not obvious. For example:

- `feat: move the gateway out of the Keycloak pod into its own pod`
- `fix: surface Kafka delivery errors via callback`
- `docs: drop MinIO from the platform offering`

## General Notes

- Never commit credentials, tokens or private keys.
- Partner-facing guides live in the
  [wiki](https://github.com/D-NAVIO-Project/d-navio-platform/wiki); the `docs/`
  folder is for the platform team.
- Prefer simple and reproducible setup instructions.
