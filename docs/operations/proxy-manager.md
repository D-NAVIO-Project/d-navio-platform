# Nginx Proxy Manager

Public reverse proxy for D-NAVIO, part of the `dnavio-platform` chart
(`templates/proxy-manager`). It is **off by default** (`proxyManager.enabled`).

- Ports 80 and 443 are published on the node.
- The admin UI is published on the node's loopback only. From your computer, run
  `ssh -L 8181:localhost:8181 <user>@d-navio.epu.ntua.gr` and open
  `http://localhost:8181`.
- Proxy hosts, certificates and users are stored in the volumes, not in Git.

## Move from the standalone release

NPM was first installed as its own Helm release, `dnavio-proxy-manager`, in
`dnavio-dev`. The dev deploy in `.github/workflows/deploy.yml` moves it over
once: it removes that release, keeps the two volume claims and hands them to
`dnavio-platform`. The proxy is down until the deploy finishes.

- **Back up both volumes before merging.**
- Do not install the standalone chart again afterwards.
- After the deploy, check that your sites load and that your proxy hosts are
  still in the UI.
