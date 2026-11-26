# CI Bootstrap

## Purpose

This document describes the CI/CD pipelines of the D-NAVIO platform repository
on GitHub.

The checks run on every push and pull request. The platform is deployed to dev,
and then to pilot, on every merge to `main`.

## Workflows

The pipelines are defined in `.github/workflows/`:

```text
validate.yml          checks; runs on every push and pull request
deploy.yml            deploys the platform; runs after Validate succeeds on main,
                      or by hand (Run workflow)
build-component.yml   shared pipeline: builds a partner's image on the VM
deploy-component.yml  shared pipeline: deploys a partner's components
test-producer.yml     builds and deploys NTUA's reference component through the
                      shared pipelines, exactly as a partner would
```

## Validate Jobs

All validate jobs run on GitHub-hosted `ubuntu-latest` runners. No secrets or
cluster access required.

| Job | What it checks |
|-----|----------------|
| `validate-yaml` | YAML syntax for `.github/`, `helm/`, `infra/` via `scripts/ci/validate-yaml.py` |
| `shellcheck` | Shell scripts in the repository — `--severity=error` |
| `helm-lint` | Platform chart with dev and pilot values; component chart with the T4.2 example |
| `kubeconform` | Rendered manifests validated against the Kubernetes 1.30 schema; the reference partner chart also passes the partner chart check |
| `docker-compose-validate` | `docker/docker-compose.dev.yml` config syntax |
| `check-executable` | Operational scripts keep their executable bit |
| `check-docs` | Key documentation files are present |

## Deploy Jobs

Deploy jobs run on the self-hosted runner on the VM (label `dnavio-vm`). They
need the GitHub environment secrets `KEYCLOAK_ADMIN_PASSWORD` and
`DNAVIO_API_CLIENT_SECRET` in each environment (`dev`, `pilot`).

Order: `dev`, then `pilot`; pilot runs only if dev succeeded.

Each deploy runs, in short:

```bash
helm upgrade --install dnavio-platform ./helm/dnavio-platform \
  --namespace <namespace> \
  --create-namespace \
  -f helm/dnavio-platform/values-<env>.yaml \
  -f <temporary file with the secrets> \
  --timeout 15m
```

and then waits for Keycloak and Kafka to roll out. The secrets are written to a
temporary values file that is deleted afterwards; they are never written to the
repository.

## Run Validate Locally

```bash
# YAML syntax
python3 scripts/ci/validate-yaml.py

# Shell lint
shellcheck --severity=error $(git ls-files '*.sh')

# Helm lint
helm lint ./helm/dnavio-platform -f helm/dnavio-platform/values-dev.yaml

# Kubernetes schema validation
helm template dnavio-platform ./helm/dnavio-platform \
  -f helm/dnavio-platform/values-dev.yaml \
  --set keycloak.adminPassword=placeholder \
  | kubeconform -strict -summary -kubernetes-version 1.30.0 -
```

## Self-Hosted Runner Setup

Register a GitHub Actions runner on the VM with the label `dnavio-vm`
(repository Settings → Actions → Runners → New self-hosted runner, Linux).

The runner's user needs:

- `kubectl` with the context `kubernetes-admin@kubernetes`;
- `helm` and `docker`;
- Python 3 with PyYAML (for the partner chart check);
- passwordless `sudo` for `ctr`, to import images built on the VM into the
  cluster. The shared pipelines print the exact sudoers line if it is missing.

The runner has administrator access to the cluster: any workflow that runs on
it can change any component. See the accepted risks in
[design/partner-integration-model.md](../design/partner-integration-model.md).

## Current Limitations

- Certificates are self-signed (one development CA per environment), so
  outside clients must be given the CA file.
- Keycloak runs in development mode, with an embedded database on a volume.
- Images are built on the VM and imported into the cluster; there is no image
  registry yet.
