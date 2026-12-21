# Nginx Proxy Manager

[Nginx Proxy Manager](https://nginxproxymanager.com/) (NPM) is the public reverse
proxy for D-NAVIO. It is part of the `dnavio-platform` chart
([templates/proxy-manager](../../helm/dnavio-platform/templates/proxy-manager))
and is **enabled in dev only**: it holds ports 80 and 443, and dev and pilot
share one VM.

## Install or update

Change the files in this repository and merge to `main`. The deploy workflow
does the rest. Settings are in the `proxyManager` section of
[values.yaml](../../helm/dnavio-platform/values.yaml), and it is enabled in
[values-dev.yaml](../../helm/dnavio-platform/values-dev.yaml).

Do not install it as a separate Helm release. It would clash with the platform's.

## Open the admin UI

The admin UI is published on the VM's loopback address as `localhost:8181`. It is
not open to the network, so reach it through an SSH tunnel. No `kubectl` command
or `sudo` is needed.

Forward port 8181 in **one** of these ways, then open `http://localhost:8181`.

- **VS Code Remote-SSH:** connect to the VM, open the **Ports** panel, select
  **Forward a Port** and enter `8181`. Open the address that the panel shows.
- **Terminal:** run this on your own computer and keep the session open:

  ```bash
  ssh -L 8181:localhost:8181 <user>@d-navio.epu.ntua.gr
  ```

- **SSH config:** add `LocalForward 8181 localhost:8181` under the VM's `Host`
  entry on your computer, and reconnect. The port is then forwarded on every
  connection.

| Problem | What to do |
|---|---|
| On the VM, `curl -i http://localhost:8181/api/` fails | Check that the `proxy-manager` pod is running |
| That works on the VM, but not from your computer | Check the tunnel. Look for an old forward that uses port 8181, then reconnect |
| Local port 8181 is already in use | Use another local port, for example `-L 8282:localhost:8181` |

### Accounts

On a new installation, **create the first account right away**. If you see a
login page and no trusted admin created the account, investigate before using it.
Give each admin their own account.

## Current proxy hosts

Proxy hosts are set up in the UI and are **not** stored in Git. Update this
section when you change them.

### `platform.d-navio.eu`

| Setting | Value |
|---|---|
| Scheme | `https` |
| Forward to | `gateway.dnavio-dev.svc.cluster.local`, port `443` |
| Certificate | Let's Encrypt for `platform.d-navio.eu` |
| Force SSL, HTTP/2 | on |
| HSTS | off |

Advanced tab:

```nginx
proxy_buffer_size 16k;
proxy_buffers 8 16k;
```

There must be no `location` rules here: the gateway decides what this name shows
(the web interface and the sign-in pages). An older setup had a `location = /`
that sent people to their account page. Remove it, or the web interface stays
hidden behind it.

**Forward to `gateway`, never to `keycloak`.** The gateway keeps the admin console
and the `master` realm closed to the public. Pointing at Keycloak would skip it.

The web interface and the sign-in pages are on this domain (`keycloak.publicUrl`), so
both need NPM running in dev. Tokens for components do not pass through
it, and the admin console stays on `keycloak.hostname`; see
[keycloak-guide.md](../keycloak-guide.md#stable-issuer-important).

## HTTPS with Let's Encrypt

1. Point the domain's DNS `A` record to the VM. If the DNS is on Cloudflare, use
   **DNS only**.
2. In the UI, add a certificate for the domain with the HTTP challenge.
3. Add a proxy host and select the certificate on its **SSL** tab.

NPM renews certificates automatically. This needs the DNS record to stay in place
and port 80 to stay reachable from the internet.

## Data and backups

| Volume claim | Path in container | Contents |
|---|---|---|
| `proxy-manager-data` | `/data` | Database, keys, generated Nginx config, logs |
| `proxy-manager-letsencrypt` | `/etc/letsencrypt` | Let's Encrypt certificates and keys |

- Both volumes are in the nightly backup, without the logs; see
  [backup.md](backup.md). With `local-path`, their folders are under
  `/opt/local-path-provisioner/` on the VM.
- Backups contain private keys, so keep them private and out of Git.
- The claims are kept on `helm uninstall`. Deleting them or the namespace may
  permanently delete the data.
- Run only one replica.
