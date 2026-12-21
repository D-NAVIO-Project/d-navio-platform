<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/PrimaryLogo-white-bg.png">
    <source media="(prefers-color-scheme: light)" srcset="assets/PrimaryLogo.png">
    <img src="assets/PrimaryLogo-white-bg.png" alt="D-NAVIO logo" width="320" />
  </picture>
</p>

# D-NAVIO Platform

The shared platform of the D-NAVIO Digital Twin ecosystem: the message broker
and identity service that the project's components use to exchange data, and
the tooling partners use to deploy their components on it.

## What it provides

- **Kafka** (KRaft, single node): the message broker. Components publish and
  read on agreed topics, and log in with a Keycloak token (OAUTHBEARER).
- **Keycloak**: identities for components and people, organisations and roles.
- **Nginx Proxy Manager**: the public web entry point, on the VM's ports 80 and
  443. It serves `platform.d-navio.eu` and runs in dev only; see
  [docs/operations/proxy-manager.md](docs/operations/proxy-manager.md).
- **A deployment path for partners**: a component chart and shared build and
  deploy pipelines, so partners deploy from their own repository.

Data stays with the component that owns it; Kafka is a delivery channel, not a
database. See [docs/architecture.md](docs/architecture.md).

## For partners

The partner guide is in the
**[wiki](https://github.com/D-NAVIO-Project/d-navio-platform/wiki)**: how the
platform works, requesting access, and deploying a component at NTUA or
connecting one from your own premises.

## Environments

Both run on the NTUA VM. Merging to `main` deploys the platform to dev, and
then to pilot.

| | Namespace | Keycloak, from outside | Kafka, from outside | Inside the cluster |
|---|---|---|---|---|
| dev | `dnavio-dev` | `https://platform.d-navio.eu`, or HTTPS port `30443` | port `30094` (SASL_SSL) | `keycloak:8080`, `kafka:9092` |
| pilot | `dnavio-pilot` | HTTPS port `32443` | port `32094` (SASL_SSL) | `keycloak:8080`, `kafka:9092` |

The Keycloak admin console is reachable only from the NTUA VPN; see
[docs/keycloak-guide.md](docs/keycloak-guide.md).

## Topics

Defined in [helm/dnavio-platform/values.yaml](helm/dnavio-platform/values.yaml)
(`kafka.topics`) and created on every deploy:

| Topic | Published by |
|---|---|
| `dnavio.dml.telemetry.raw` | DML (T4.2) |
| `dnavio.dml.telemetry.normalized` | DML (T4.2) |
| `dnavio.dml.deadletter` | DML (T4.2) |
| `dnavio.frs.failures.reported` | FRS (T4.2) |
| `dnavio.frs.hydra.probability-update` | FRS (T4.2) |
| `dnavio.hydra.riskscores` | HYDRA |
| `dnavio.frs.incidents.cyber` | Cybersecurity toolkit |
| `dnavio.ops.admin-audit` | Platform administration only (an enforced access rule) |

## Installing and deploying

The platform is deployed by the **Deploy** pipeline
([.github/workflows/deploy.yml](.github/workflows/deploy.yml)) on every merge to
`main`, not by hand. To set up a cluster and the pipeline from scratch, see
[docs/install-k8s.md](docs/install-k8s.md).

To check that a running environment works end to end (token, read, write,
refusals), run on the VM:

```bash
scripts/demo/wp4-platform-demo.sh dnavio-dev
```

For the health of the whole cluster (pods, restarts, storage, Kafka, memory),
see [docs/operations/cluster-overview.md](docs/operations/cluster-overview.md).

## Trying it locally

A Docker Compose file starts Kafka and Keycloak on your machine:

```bash
docker compose -f docker/docker-compose.dev.yml up -d
```

It is for trying things out only: Kafka runs without login, and Keycloak in
development mode (`admin` / `adminadmin`). See
[docs/install-docker.md](docs/install-docker.md).

## Repository structure

```text
.github/workflows/   checks (validate), platform deploy, shared partner pipelines
apps/
  test-producer/     NTUA reference component, deployed like a partner's
  partner-mock/      mock outside partner that tests the external connection path
assets/              logos
docker/              local Docker Compose stack
docs/
  architecture.md    the platform and where data lives
  install-k8s.md     setting up a cluster and the deploy pipeline
  install-docker.md  the local stack
  kafka-guide.md, keycloak-guide.md, sso-partner-integration.md
  operations/        CI, Kafka authentication, access model, T4.2 integration,
                     cluster overview, proxy manager, web interface
  design/            partner integration model
helm/
  dnavio-platform/   the platform chart: Kafka, Keycloak, topics, identities,
                     gateway, proxy manager
  dnavio-component/  the chart partners deploy their components with
infra/               storage provisioner for a fresh single-node cluster
scripts/
  demo/              end-to-end platform demo
  operations/        cluster and Kafka health overview
  tests/             T4.2 integration smoke test
  tls/               development certificates
  kafka/, keycloak/  operator helpers
  partner-policy/    checks a partner's own chart before it is deployed
  ci/                checks used by the pipelines: YAML, leaked secrets, unsafe
                     pipelines
```

## Contributing

Please read [CONTRIBUTING.md](CONTRIBUTING.md).

## Authors

- Michael Kontoulis
- George Doukas
- George Nanos
