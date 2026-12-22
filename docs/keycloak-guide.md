# Keycloak Guide

## Purpose

Keycloak is the identity and access management layer for the D-NAVIO platform.
It issues OAuth tokens that platform services and external partners use to
authenticate to platform resources — currently Kafka, and future backends.

## Realm and Client

| Object | Value | Notes |
|--------|-------|-------|
| Realm | `d-navio` | All platform auth lives here. `master` is admin-only. |
| Client | `dnavio-api` | Confidential, client-credentials (service account) flow. |

Both are created and reconciled automatically by the `keycloak-realm-bootstrap`
Helm hook Job on every install/upgrade — there are no manual UI steps. The
client's secret is taken from the `keycloak-client-secrets` Kubernetes Secret
(injected at deploy time, never committed).

## Stable Issuer (important)

Keycloak has two fixed addresses, both set in the Helm values:

| Setting | Used for | dev | pilot |
|---------|----------|-----|-------|
| `keycloak.hostname` (`KC_HOSTNAME`) | Admin console and `master` realm | `https://147.102.6.143:30443` | `https://147.102.6.143:32443` |
| `keycloak.publicUrl` (the realm's Frontend URL) | User login pages and the issuer of the `d-navio` realm | `https://platform.d-navio.eu` | not set: `keycloak.hostname` is used |

Every token of the realm therefore carries the **same `iss` claim**, regardless
of how it was requested: in-cluster (`keycloak:8080`), through either address, or
by a partner. Kafka validates `iss` against this exact value. Its
`EXPECTED_ISSUER` comes from the *same* setting, so the two cannot drift.
`KC_HOSTNAME_BACKCHANNEL_DYNAMIC=true` lets in-cluster clients keep using the
token endpoint at `keycloak:8080`.

The setup job writes `keycloak.publicUrl` into the realm on every deploy. Change
it in the values, not in the admin console: a change made there breaks Kafka
logins until the next deploy.

**Changing the issuer** (setting, changing or clearing `keycloak.publicUrl`):

- Kafka restarts, and refuses tokens issued before the change. Clients recover
  when they fetch a new token, within 5 minutes.
- A service that checks `iss` itself needs the new value at the same moment.
  Clients that only fetch tokens and pass them on need no change.
- An application where users log in must use the new address as its Keycloak
  base URL. OIDC libraries refuse an issuer that differs from it.
- To undo it, restore the old value and deploy again.

## TLS

From outside the cluster, Keycloak is reachable only over **HTTPS**, through the
platform gateway (NodePort `30443`, Service `gateway`), so all external/partner
traffic — where client secrets are POSTed — is encrypted. There is no plain-HTTP port outside
the cluster. Inside the cluster, Keycloak serves HTTP on `keycloak:8080`.

The server certificate comes from the `dnavio-tls` Kubernetes Secret, generated
per-namespace by `scripts/tls/generate-dev-cert.sh` (a **self-signed dev CA**,
SAN = the node IP). Each environment (dev, pilot) has its own CA. The
script writes the CA cert to `./<namespace>-ca.crt` — distribute that file
out-of-band to any client (curl, Kafka, a partner) that must validate the server;
it is git-ignored and never committed. In-cluster clients continue to use plain
HTTP on `keycloak:8080` (trusted network), so the broker's JWKS fetch never needs
to trust the self-signed cert.

In dev, `https://platform.d-navio.eu` reaches the same gateway through Nginx
Proxy Manager, with a Let's Encrypt certificate that clients already trust: no CA
file is needed there. See [operations/proxy-manager.md](operations/proxy-manager.md).

> This is a dev CA. Replace it with a properly issued certificate in
> `feat/secrets-management` before production use.

## Persistence

Keycloak runs in `start-dev` mode with an H2 database stored on a
PersistentVolumeClaim (`keycloak-data`). The realm, client, and users therefore
survive pod restarts. (A production-grade external database is a later
hardening step.)

## Endpoints

| Context | URL |
|---------|-----|
| In-cluster (backchannel) | `http://keycloak:8080` |
| User login (dev) | `https://platform.d-navio.eu` |
| Admin console | `https://147.102.6.143:30443`, from the NTUA VPN only |
| Token endpoint | `https://platform.d-navio.eu/realms/d-navio/protocol/openid-connect/token`, or the same path on `https://147.102.6.143:30443` |
| Issuer (`iss`) | `https://platform.d-navio.eu/realms/d-navio`, from either endpoint |

These are the dev addresses. Pilot uses `https://147.102.6.143:32443` for all of them.

## Admin Console

The admin console and the `master` realm are reachable only from the source
ranges in `gateway.keycloak.adminAllowedCIDRs` (the NTUA VPN). The platform
gateway (nginx, its own pod: Deployment, Service and ConfigMap `gateway`)
enforces this for all traffic from outside the cluster; from any other address
these pages answer `403`. The platform realm's endpoints (tokens, login pages)
stay open to everyone. To change who may reach the console, edit the list and
redeploy the platform: only the gateway restarts, not Keycloak.

To see who was let in or refused: `kubectl logs -n dnavio-dev deploy/gateway --tail=50`.

Locked out? The admin CLI still works from the VM, inside the pod:
`kubectl exec -n dnavio-dev deploy/keycloak -c keycloak -- /opt/keycloak/bin/kcadm.sh ...`.

Connect to the VPN, open `https://147.102.6.143:30443` and log in with the admin credentials from the
`keycloak-credentials` Secret (username `admin`). The self-signed dev cert will
trigger a browser warning — expected. The "temporary admin user" banner is also
expected; creating a permanent admin account is a hardening follow-up.

## Login Page

The `d-navio` realm has its own login page, in
[helm/dnavio-platform/files/keycloak-theme](../helm/dnavio-platform/files/keycloak-theme):

| File (under `login/`) | What it sets |
|---|---|
| `resources/css/dnavio.css` | Colours and layout, light and dark. The colour variables are at the top |
| `resources/img/logo.png`, `favicon.ico` | Logo and browser tab icon |
| `resources/img/background.jpg` | Page background, shown under a light or dark wash (`--dn-page-wash` in the CSS). Keep it under 200 KB: Helm stores the whole platform in 1 MB, and every KB of photo takes almost three. Above that, every deploy fails |
| `messages/messages_en.properties` | Wording that differs from Keycloak's |
| `theme.properties` | Builds on Keycloak's own theme, `keycloak.v2` |

To change it, edit the files and merge. The new look shows about a minute after
the deploy, without a Keycloak restart. A new file is picked up automatically,
but adding or removing one restarts Keycloak.

To try a change on your own machine first, start a local Keycloak with the theme:

```bash
docker run --rm -p 127.0.0.1:8080:8080 \
  -e KC_BOOTSTRAP_ADMIN_USERNAME=admin -e KC_BOOTSTRAP_ADMIN_PASSWORD=admin \
  -v "$PWD/helm/dnavio-platform/files/keycloak-theme:/opt/keycloak/themes/dnavio:ro" \
  quay.io/keycloak/keycloak:26.1 start-dev
```

Open `http://localhost:8080/admin`, create a realm, choose `dnavio` under Realm
settings → Themes → Login theme, and open
`http://localhost:8080/realms/<realm>/account`. Edits show when you reload.

The admin console and the account page after login keep Keycloak's own look. To go
back to Keycloak's login page, set `keycloak.loginTheme` to `""` and deploy. After
a Keycloak upgrade, look at the login page once: the theme changes no templates,
but Keycloak may change its own page.

## Accounts for People

Keycloak is the single sign-on (SSO) of D-NAVIO's web applications. People don't
work in Keycloak: they open an application, it sends them to the sign-in page, and
they come back signed in. The next application lets them in without asking again.

For that they need an account in the `d-navio` realm. It gives no access to the admin console, which has its own accounts in
the `master` realm, nor to Kafka, which accepts only components' tokens (see
[operations/kafka-auth.md](operations/kafka-auth.md)).

Names and email addresses are personal data. Keep the list on the VM, outside this
repository:

```bash
nano ~/people.csv
```

```text
email,first_name,last_name,organisation,roles
jane.doe@example.org,Jane,Doe,mag,analyst
```

`organisation` is an alias from `keycloak.organizations` and `roles` come from
`keycloak.realmRoles` in [values.yaml](../helm/dnavio-platform/values.yaml). Several
roles are separated by `;`, and the field may be empty.

Check the file first, then create the accounts:

```bash
python3 scripts/keycloak/create-users.py dnavio-dev ~/people.csv --dry-run
```

```bash
python3 scripts/keycloak/create-users.py dnavio-dev ~/people.csv
```

The script prints a temporary password for each new person, once. Send it to them
privately; they choose their own at the first login. Running the script again keeps
existing passwords and only adds what is missing. Delete the file afterwards.

- **Forgotten password or lost access:** admin console → `d-navio` realm → Users →
  the person → Credentials → Reset password, with *Temporary* on. The platform
  sends no email, so people cannot reset it themselves.
- **Someone leaves:** same page, switch *Enabled* off, or delete the user.
- **Too many wrong passwords** lock an account for a short while; it opens again by
  itself.

### Applications that use the sign-in

Each application has an entry in `keycloak.loginClients`, with the addresses it
runs on. The setup job creates it in Keycloak. It has no secret, because it runs in
the browser, and no access to Kafka. See
[operations/web-interface.md](operations/web-interface.md) for the D-NAVIO web
interface.

## Getting a Token

Using the helper script (requires the client secret; point `KEYCLOAK_CACERT` at
the environment's CA file for the self-signed cert):

```bash
DNAVIO_CLIENT_SECRET=<secret> KEYCLOAK_CACERT=dnavio-dev-ca.crt \
  ./scripts/keycloak/get-token.sh
```

Or directly:

```bash
curl -s --cacert dnavio-dev-ca.crt -X POST \
  https://147.102.6.143:30443/realms/d-navio/protocol/openid-connect/token \
  -H "Content-Type: application/x-www-form-urlencoded" \
  -d grant_type=client_credentials \
  -d client_id=dnavio-api \
  -d client_secret=<secret>
```

Tokens are valid for 300 seconds. Kafka clients refresh them automatically.

## Health Check

```bash
./scripts/keycloak/check-keycloak.sh
```

Verifies the Keycloak pod is Running and the `d-navio` realm responds.

## Next Steps

- Replace the temporary admin with a permanent admin account
- Per-partner clients and realm roles (authorization) — `feat/rbac-access-model`
- Production CA-issued certificate + external database — `feat/secrets-management`
