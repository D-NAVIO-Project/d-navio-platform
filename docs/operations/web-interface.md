# Web Interface (d-navio-ui)

How the D-NAVIO web interface (repository `D-NAVIO-Project/d-navio-ui`) runs on
the platform and signs people in.

## How it fits together

People open `https://platform.d-navio.eu` and see the web interface. When they
sign in, it sends them to Keycloak's sign-in page and gets them back signed in.
Any other application in [`keycloak.loginClients`](../keycloak-guide.md#applications-that-use-the-sign-in)
then lets them in without asking again.

```text
browser ──► Nginx Proxy Manager ──► gateway ──┬─ /realms/d-navio/, /resources/ ──► Keycloak
            platform.d-navio.eu               └─ everything else ────────────────► ui-web (the web interface)
```

Both share one address on purpose: the interface checks in the background whether
someone is already signed in, and browsers block that check between different
sites.

| The platform provides | Where |
|---|---|
| The login client `d-navio-web`: no secret, PKCE required, only for `https://platform.d-navio.eu` and `http://localhost:4200` | `keycloak.loginClients` in [values-dev.yaml](../../helm/dnavio-platform/values-dev.yaml) |
| The route to the Service `ui-web`, port 8080 | `gateway.webInterface` in [values.yaml](../../helm/dnavio-platform/values.yaml) |
| Accounts for people | [keycloak-guide.md](../keycloak-guide.md#accounts-for-people) |

The paths `/realms/`, `/resources/` and `/admin/` belong to Keycloak. The interface
cannot have pages there. While the interface is not running, people get their
account page instead.

This is set up in **dev** only. Pilot has no public name yet.

## What d-navio-ui needs

### 1. Keycloak settings

In `src/environments/environment.ts` and `environment.development.ts`:

```ts
keycloak: {
  url: 'https://platform.d-navio.eu',
  realm: 'd-navio',
  clientId: 'd-navio-web',
},
```

For local development with the real sign-in, set `auth.enabled` to `true` and use
the default address `http://localhost:4200`.

### 2. `deploy/nginx.conf`

Serves the built application, and sends unknown paths such as `/hub` to it.

```nginx
server {
    listen 8080;
    server_tokens off;
    root /usr/share/nginx/html;

    location = /healthz {
        access_log off;
        default_type text/plain;
        return 200 "ok\n";
    }
    location / {
        try_files $uri /index.html;
    }
    # Always fetched again, so a new version shows immediately. The other files
    # have a new name in every build.
    location = /index.html {
        add_header Cache-Control "no-cache";
    }
}
```

### 3. `deploy/Dockerfile`

Only packs the files. The application itself is built in the pipeline, on a GitHub
machine: an Angular build needs more memory than the platform VM can spare.

```dockerfile
FROM nginxinc/nginx-unprivileged:1.27-alpine
COPY deploy/nginx.conf /etc/nginx/conf.d/default.conf
COPY dist /usr/share/nginx/html
```

### 4. `deploy/dnavio-values.yaml`

```yaml
partner: ui
components:
  - name: web          # with the partner id: ui-web, the Service the gateway looks for
    image: ui/web
    memory: 64Mi
    port: 8080
    health: /healthz
```

### 5. `.github/workflows/dnavio-deploy.yml`

```yaml
name: Deploy to D-NAVIO
on:
  push:
    branches: [main]
  workflow_dispatch:

permissions:
  contents: read

jobs:
  app:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-node@v4
        with:
          node-version: 24
          cache: npm
      - run: npm ci
      - run: npm run build
      - uses: actions/upload-artifact@v4
        with:
          name: web
          path: dist/d-navio/browser
          if-no-files-found: error
          retention-days: 1

  image:
    needs: app
    uses: D-NAVIO-Project/d-navio-platform/.github/workflows/build-component.yml@main
    with:
      partner: ui
      image: web
      dockerfile: deploy/Dockerfile
      artifact: web

  deploy:
    needs: image
    uses: D-NAVIO-Project/d-navio-platform/.github/workflows/deploy-component.yml@main
    with:
      partner: ui
      values: deploy/dnavio-values.yaml
      environment: dev
      platform-ref: main
      logs: true
```

The runner on the VM must be available to the `d-navio-ui` repository
(organisation Settings → Actions → Runner groups).

## Going live

1. Merge the platform side, and wait for Deploy to finish.
2. Merge the files above in `d-navio-ui`. Its pipeline deploys `ui-web`.
3. In Nginx Proxy Manager, remove the `location = /` rule from the Advanced tab of
   `platform.d-navio.eu`; see [proxy-manager.md](proxy-manager.md#platformd-navioeu).
   Until then the front page still goes to the account page.
4. Open `https://platform.d-navio.eu` in a private window and sign in.

## What the interface knows about a person

After sign-in, the token contains:

| What | Where in the token |
|---|---|
| Name, username, email | `name`, `preferred_username`, `email` |
| Roles (`operator`, `analyst`, …) | `realm_access.roles` |
| Organisation and the vessels it may see | `organization`, if the application asks for the scope `organization` |

Hiding something in the browser does not protect it. Whatever serves the data must
check the token and these values itself.

## When it gets a backend

- The interface already sends its token with requests to `/api`. That path needs a
  route in the gateway, which does not exist yet.
- The backend checks that token: signature, issuer
  `https://platform.d-navio.eu/realms/d-navio`, and the person's roles.
- To read or publish on Kafka it uses its **own service account**, for example
  `svc-ui` in `keycloak.componentClients`. Kafka refuses people's tokens.
