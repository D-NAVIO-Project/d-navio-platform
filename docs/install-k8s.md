# Installing the Platform on Kubernetes

How the D-NAVIO platform is set up on a Kubernetes cluster. On the NTUA VM
this is done once; after that, every merge to `main` redeploys the platform
through the Deploy pipeline.

For trying things locally without Kubernetes, see
[install-docker.md](install-docker.md).

## 1. Cluster

- A single-node cluster, validated with kubeadm and Flannel, with `kubectl` and
  `helm` on the VM.
- A default storage class. Bare kubeadm clusters have none, so install the
  vendored local-path provisioner (v0.0.30):

  ```bash
  kubectl apply -f infra/local-path-provisioner.yaml
  ```

  ```bash
  kubectl get storageclass
  ```

  Expected:

  ```text
  NAME                   PROVISIONER             RECLAIMPOLICY   VOLUMEBINDINGMODE
  local-path (default)   rancher.io/local-path   Delete          WaitForFirstConsumer
  ```

  > The local-path provisioner suits a single-node development cluster only.
  > A production-like setup needs proper storage (Longhorn, Rook/Ceph, NFS CSI
  > or cloud volumes).

## 2. Namespaces and certificates

Keycloak's HTTPS port and Kafka's outside listener need a certificate in each
environment. Create the namespaces, then one certificate per namespace:

```bash
kubectl create namespace dnavio-dev
```

```bash
kubectl create namespace dnavio-pilot
```

```bash
scripts/tls/generate-dev-cert.sh dnavio-dev <VM address>
```

```bash
scripts/tls/generate-dev-cert.sh dnavio-pilot <VM address>
```

Each run creates a new self-signed CA and stores the server certificate in the
Secret `dnavio-tls` of that namespace. It also writes `<namespace>-ca.crt` in
the current folder: partners connecting from outside need this file to trust
the platform. Send it to them privately; it is git-ignored and never committed.

## 3. Deploy pipeline

The platform is deployed by
[.github/workflows/deploy.yml](../.github/workflows/deploy.yml), which runs on a
self-hosted GitHub Actions runner on the VM.

- **Runner:** register one on the VM with the label `dnavio-vm` (repository
  Settings → Actions → Runners).
- **What the runner's user needs:** `kubectl` with the context
  `kubernetes-admin@kubernetes`, `helm`, `docker`, Python 3 with PyYAML, and
  passwordless `sudo` for `ctr` (to import images built on the VM). The
  pipelines print the exact sudoers line if it is missing.
- **GitHub environments** `dev` and `pilot`, each with the secrets
  `KEYCLOAK_ADMIN_PASSWORD` and `DNAVIO_API_CLIENT_SECRET`.

More detail: [operations/ci-bootstrap.md](operations/ci-bootstrap.md).

## 4. Deploy

- **Normally:** merge to `main`. The Validate checks run, then Deploy installs
  the platform in `dnavio-dev`, and then in `dnavio-pilot`.
- **By hand:** Actions → Deploy → Run workflow.

Settings: [values.yaml](../helm/dnavio-platform/values.yaml), with overrides in
[values-dev.yaml](../helm/dnavio-platform/values-dev.yaml) and
[values-pilot.yaml](../helm/dnavio-platform/values-pilot.yaml).

## 5. Check

```bash
kubectl get pods -n dnavio-dev
```

Kafka and Keycloak should be `Running`.

```bash
kubectl get jobs -n dnavio-dev
```

The setup jobs `keycloak-realm-bootstrap`, `kafka-topics-init` and
`kafka-acls-init` should be complete.

Then check end to end (token, read, write, refusals):

```bash
scripts/demo/wp4-platform-demo.sh dnavio-dev
```

## Reaching the platform

| From | Kafka | Keycloak |
|---|---|---|
| Inside the cluster | `kafka:9092`, `SASL_PLAINTEXT` + `OAUTHBEARER` | `http://keycloak:8080` |
| Outside, dev | `<VM address>:30094`, `SASL_SSL` + `OAUTHBEARER` | `https://<VM address>:30443` |
| Outside, pilot | `<VM address>:32094`, `SASL_SSL` + `OAUTHBEARER` | `https://<VM address>:32443` |

The Keycloak admin console is reachable only from the allowed addresses; see
[keycloak-guide.md](keycloak-guide.md).

## Removing the platform

**Do not delete the namespaces.** They also hold partners' components and
T4.2's databases.

To remove only the platform from one environment:

```bash
helm uninstall dnavio-platform -n dnavio-dev
```

This also deletes Kafka's stored data. Keycloak's data and the backups
([operations/backup.md](operations/backup.md)) are kept. So are the component
credentials (`dnavio-component-credentials`): components keep their secrets when the
platform is installed again.
