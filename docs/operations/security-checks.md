# Security Checks

What the pipelines check on every push, for this repository and for partners'
repositories. The checks are our own scripts, in
[scripts/ci](../../scripts/ci): they need only Python and git, and use no outside
service or action.

| Check | Finds | Script |
|---|---|---|
| **Leaked secrets** | Passwords, keys and tokens, also in files that were changed or deleted since | [check_secrets.py](../../scripts/ci/check_secrets.py) |
| **Unsafe pipelines** | Outside actions their owner can change, programs downloaded without a checksum, text from strangers used in a command, a pull request that can reach the platform VM | [check_workflows.py](../../scripts/ci/check_workflows.py) |

Both stop the pipeline when they find something.

## When a secret is found

1. **Replace it first.** Create a new password, key or token and switch off the old
   one. Deleting it from the code is not enough: everyone who has a copy of the
   repository also has its history.
2. Then remove it from the code.
3. Add the old value's fingerprint, printed by the check, to
   `.github/allowed-secrets.txt` with the reason, e.g. `replaced on 2027-01-10`.

If it is not a secret at all, such as an example, do only step 3.

To check before you push:

```bash
python3 scripts/ci/check_secrets.py
```

## For partners

Add a job to the deploy pipeline, and make the build wait for it:

```yaml
jobs:
  check:
    uses: D-NAVIO-Project/d-navio-platform/.github/workflows/check-component.yml@main

  build:
    needs: check
    # ... as before
```

It runs on a GitHub machine, not on the platform VM. In a private repository it uses
a minute or two of the organisation's free Actions time per push.

## What our own scripts cannot do

**Known holes in libraries.** New ones are published every day, so a check needs a
list that someone keeps up to date. GitHub has one and compares it with your
repository for free, private ones included: repository **Settings → Advanced
Security → Dependabot alerts**. The check for secrets also knows only the kinds of
keys listed in the script; add a line there for a new one.
