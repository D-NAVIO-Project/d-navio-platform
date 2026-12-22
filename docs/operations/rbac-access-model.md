# D-NAVIO RBAC / Access Model

> **Status:** identities, roles and organisations are in place. Topic access follows a
> list, enforced step by step: see [topic-access.md](topic-access.md).

## Purpose

Define who (humans) and what (services) may access D-NAVIO platform resources,
and how that is realised in Keycloak and Kafka. This operationalises the access
requirements of the D4.1 architecture.

## Grounding in D4.1

| Reference | Requirement | Effect on this model |
|-----------|-------------|----------------------|
| AP01 — Single Entry & Trust Boundary | All access via the platform; backend/internal services accept only tokenized calls | Keycloak is the sole identity authority; no anonymous access |
| AP06 — Security by Design | Zero-trust, **least privilege**, service-to-service tokens, audit trails | One identity per component; grant only the topics/APIs each needs |
| AP02 — Separation of Concerns | Distinct components (DYNAMO, DML, DSS, XAI, Cybersecurity, FRS, XDTLib) | One service account per component |
| NFR-AUTH-01 | Reject invalid/expired tokens; **log security events** | Broker/API validate tokens; auth failures are logged |
| FR-AUTH-02 / PLATFORM-REQ-07 | Role-based access — Operator, Analyst, Integrator, Admin | Four human realm roles |

## Principal Types

D-NAVIO has two kinds of principal, both issued by the `d-navio` Keycloak realm.

### 1. Machine identities (service accounts)

Confidential clients using the **client-credentials** grant. One per component so
that least privilege (AP06) and audit (NFR-AUTH-01) are per-component.

Naming convention: `svc-<component>`.

**In scope for this branch (near-term integration):**

| Client | Component | Notes |
|--------|-----------|-------|
| `svc-dml` | Data Management Layer | Ingestion/streaming; owns `dnavio.dml.*` topics |
| `svc-frs` | Failure Reporting System | Owns `dnavio.frs.*` topics |
| `svc-dynamo` | DYNAMO Core | DT orchestration/execution |

**Deferred to per-component onboarding:** `svc-dss`, `svc-xai`,
`svc-cybersecurity`, `svc-xdtlib`, `svc-ui-backend`.

> The existing `dnavio-api` client is retained as the platform **operations/tooling**
> identity (used by the Kafka scripts and the `kafka-topics-init` Job). It is not a
> component identity and will not receive component-scoped ACLs.
>
> Operational topics (e.g. `dnavio.dml.deadletter`) are consumed by a **platform-ops
> service account** — referred to as `svc-platform-ops` and currently fulfilled by
> `dnavio-api`. A human role is **never** a Kafka client principal.

### 2. Human roles (realm roles)

Assigned to users; surfaced by the UI (FR-AUTH-02). Enforced by the UI/backend
once those exist — defined here so the model is stable.

| Role | Intended capabilities (from D4.1) | Example requirements |
|------|-----------------------------------|----------------------|
| `operator` | Monitor vessel systems, dashboards, view DSS recommendations, receive alerts | FR-OPS-02, FR-DSS-01/02 |
| `analyst` | View/search incidents & failure reports, deeper analysis | FR-INC-01/02 |
| `integrator` | Request promotions Dev→Test→Operational, manage templates/components | FR-PLM-01, AP11 |
| `admin` | User/role administration, platform health, governance exports | FR-OBS-01, FR-GOV-02 |
| `data-steward` | Review data quality: accepted, rejected and dead-lettered records | DML specification (data quality panel) |

The roles and their descriptions are defined in `keycloak.realmRoles`
(`helm/dnavio-platform/values.yaml`). Roles used by one component only (for
example HYDRA's modellers) are defined on that component's own client, not here.

Roles are additive; a user may hold several. `admin` is not a Keycloak realm-admin —
it is a platform role within the `d-navio` realm. Human roles are **never** used as
Kafka client principals; machine access to Kafka is always via a `svc-*` service
account.

### 3. Organisations

Every person belongs to an organisation: a consortium partner or a pilot
company. Organisations use Keycloak's Organizations feature and are defined in
`keycloak.organizations` (`helm/dnavio-platform/values.yaml`); the bootstrap Job
creates and reconciles them on every deploy.

| Organisation | Type | Vessels its members may see |
|--------------|------|-----------------------------|
| NTUA, TUBS, UTH, MAG, CAT, DIAMATIX, METIS | `partner` | all (`*`) |
| DANAOS | `pilot` | `DN-CNT-001`, `DN-CNT-002` |
| COLUMBIA | `pilot` | `CB-PAX-001` |

A role says **what** a person may do; the organisation says **whose data** they
may see. Both reach the token, and the user interface enforces them:

```json
{
  "preferred_username": "jane.doe",
  "realm_access": { "roles": ["operator"] },
  "organization": {
    "danaos": { "id": "…", "type": ["pilot"], "vessels": ["DN-CNT-001", "DN-CNT-002"] }
  }
}
```

The `organization` claim is present when the client requests the scope
`organization` (an optional client scope of the realm).

People are **not** defined in this repository. An administrator invites them
from the admin console (Organizations → the organisation → Members → Invite
member) and assigns their roles there. Email domains are optional
(`domains:`); Keycloak requires one per organisation, so a reserved placeholder
(`<alias>.d-navio.invalid`) is used until a real one is set.

Service accounts (`svc-*`) are not members of organisations; their owner is
recorded in the client's description.

## Connection Access Coverage

How each connection into and out of the platform is authenticated. The D-NAVIO
platform secures the resources it operates — the message bus (Kafka) and IAM
(Keycloak). Partner-owned datastores (MongoDB,
PostgreSQL) are provisioned and secured by the owning component, not the platform.

| Connection | Mechanism | Status |
|------------|-----------|--------|
| Components → Kafka | SASL/OAUTHBEARER `d-navio` token via a `svc-*` service account | Implemented |
| Components → MongoDB | Datastore owned/secured by the component; credentials not platform-issued | Component-owned (out of platform scope) |
| Components → PostgreSQL | As MongoDB — component-owned datastore | Component-owned (out of platform scope) |
| External components → Kafka | External NodePort listener, `d-navio` token via a partner client | Mechanism ready; partner client at onboarding |
| External components → MongoDB | Partner-side datastore, not exposed by the platform | Out of platform scope |
| CI/CD → Kubernetes | GitHub Actions self-hosted runner on `dnavio-vm` using a kubeconfig context (cluster RBAC, not Keycloak) | Implemented |
| Maggioli ↔ D-NAVIO | Keycloak client in `d-navio` realm → Kafka external listener; token from the external Keycloak URL | Mechanism ready; client at onboarding |
| Component ↔ Component APIs (optional) | Service-to-service tokens (client credentials), AP01 trust boundary + AP05 versioned contracts | Proposed / future |

Kubernetes cluster access (kubeconfig / RBAC) and partner datastore access are
deliberately **out of the Keycloak scope** — Keycloak governs platform application
identity, not cluster or partner-internal infrastructure.

## Kafka Authorization

- **Authentication:** the INTERNAL and EXTERNAL listeners require a valid token of a
  component. The loopback BROKER and CONTROLLER listeners are internal and not
  exposed to partners (see [kafka-auth.md](kafka-auth.md)).
- **Authorization:** `kafka.access` in the Helm values lists what each `svc-*`
  identity may publish and read. The Kafka principal is the client id, e.g.
  `User:svc-dml`. The current list, and how far it is enforced in each environment,
  are in [topic-access.md](topic-access.md).

## Contract Collection Template

For a new component, its owner completes the following. It is the input for its entry in
`kafka.access`.

```yaml
component: <name>              # e.g. DML, FRS, DYNAMO
service_account: svc-<name>
produces:
  - topic: dnavio.<domain>.<event>
    format: <json|avro>        # per AP05 Explicit Data Contracts
    schema_ref: <link/version> # versioned schema
consumes:
  - topic: dnavio.<domain>.<event>
    consumer_group: <group-id>
apis_exposed:                  # optional, for future API-level RBAC
  - path: <route>
    roles_allowed: [operator|analyst|integrator|admin]
```

## Realisation in Keycloak

- Service-account clients (`svc-dml`, `svc-frs`, `svc-dynamo`), realm roles
  (`operator`, `analyst`, `integrator`, `admin`, `data-steward`) and
  organisations are created idempotently by the `keycloak-realm-bootstrap` Job,
  alongside the existing `dnavio-api` client. A failure in the organisation
  step is logged as a warning and does not fail the deploy.
- Client secrets come from the `keycloak-client-secrets` Secret (injected at
  deploy time, never committed) — same pattern as `dnavio-api`.
- Human role→user assignment is manual (or via future user-federation) until the
  UI/identity onboarding flow exists.

## Audit & Logging (NFR-AUTH-01)

- Kafka logs every failed authentication (`invalid_token`) and every refusal by the
  access rules (`is Denied`).
- Keycloak event logging (login/token events) should be enabled on the `d-navio`
  realm as part of the enforcement follow-up.

## Out of Scope / Next Steps

1. Topic access: `rules` in pilot, then `strict` in both ([topic-access.md](topic-access.md)).
2. Add remaining service accounts (`svc-dss`, `svc-xai`, `svc-cybersecurity`,
   `svc-xdtlib`, `svc-ui-backend`) at their onboarding.
3. API-level RBAC (roles → routes) when the UI/backend lands.
4. Enable Keycloak realm event logging; TLS is tracked in `feat/secrets-management`.
