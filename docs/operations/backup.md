# Backup

Every night the platform saves what cannot be rebuilt from this repository:

| Saved | Because |
|---|---|
| Keycloak: people's accounts and passwords, organisation members, clients | Made by hand in the admin console |
| Nginx Proxy Manager (dev): proxy hosts, admin accounts, certificates | Made by hand in its UI |
| The Secrets: Keycloak's admin login, components' credentials, our certificate | Created once, on the VM only |

Not included: messages and access rules in Kafka (a deploy sets the rules again), and T4.2's databases, which are T4.2's to back up.

Nothing is stopped for it. Keycloak's database is copied at a moment when nothing is
written to it, and Keycloak then reads the copy in a separate container: a copy it
cannot read is never kept. The last 14 backups stay, in the volume `platform-backups` of each
environment. Settings: `backup` in
[values.yaml](../../helm/dnavio-platform/values.yaml).

> **These backups are on the same disk as the platform.** They help after a mistake,
> a bad update or an uninstall, but not if the VM or its disk is lost. For that, a copy
> has to go to another machine regularly; until this is automatic, use `get` below.

**A backup holds secrets:** scrambled passwords, client secrets and private keys. Keep
every copy private, never in Git, an email or a pipeline's files.

## Using it

On the VM, in this repository's folder:

| To | Run |
|---|---|
| Make a backup now, e.g. before a risky change | `scripts/operations/backup.sh now dnavio-dev` |
| See what there is | `scripts/operations/backup.sh list dnavio-dev` |
| Copy the newest one to this folder | `scripts/operations/backup.sh get dnavio-dev` |
| Check that the nightly ones work | `scripts/operations/backup.sh check dnavio-dev dnavio-pilot` |

The pipeline [backup-check.yml](../../.github/workflows/backup-check.yml) runs the last
one every morning and fails if a backup is missing or older than two days.

## Restoring Keycloak

```bash
scripts/operations/backup.sh restore dnavio-dev
```

It uses the newest backup, or the one you name after the namespace, and asks before it
changes anything. Sign-in stops for a minute or two. What was changed in Keycloak after
that backup is lost; the database from before the restore is kept next to the new one.

Then run **Actions → Deploy**, so that settings changed since the backup are applied
again.

## Restoring the rest

- **Nginx Proxy Manager:** the file contains `proxy-manager/data` and
  `proxy-manager/letsencrypt`. Stop it
  (`kubectl scale deployment/proxy-manager -n dnavio-dev --replicas=0`), put both back
  into its volumes, and start it again. See
  [proxy-manager.md](proxy-manager.md#data-and-backups). This has not been rehearsed yet.
- **On a new cluster:** first create the Secrets from `secrets/`, so that components
  keep their credentials. Then deploy the platform and restore Keycloak.
- **Into a newer Keycloak or another database:** `keycloak/export` holds the same data
  in Keycloak's own format, for `kc.sh import --dir` into an empty one.
