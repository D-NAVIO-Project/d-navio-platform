"""Pack the platform's backup into one file. Runs in the platform-backup CronJob.

    /work/keycloak    a copy of Keycloak's database, and the same data exported from
                      that copy by Keycloak itself (which proves it is readable)
    /proxy            Nginx Proxy Manager's volumes, read-only (only where it runs)
    /secrets          the Secrets that cannot be created again
    /backups          where the finished files go

The file is written under another name, read back, and only then given its final
name, so a broken backup never looks like a good one. Old files are removed last.
"""
import hashlib
import json
import os
import pathlib
import sqlite3
import sys
import tarfile
import time

WORK, PROXY, SECRETS, BACKUPS = (pathlib.Path(p) for p in ("/work", "/proxy", "/secrets", "/backups"))
NAMESPACE, REALM = os.environ["NAMESPACE"], os.environ["REALM"]
KEEP = int(os.environ["KEEP"])


def keycloak_summary():
    """Read Keycloak's export; stop if something essential is missing."""
    export = WORK / "keycloak/export"
    realms = {json.loads(p.read_text(encoding="utf-8"))["realm"]: json.loads(p.read_text(encoding="utf-8"))
              for p in export.glob("*-realm.json")}
    if set(realms) < {"master", REALM}:
        sys.exit("Keycloak's export has no realm {} or master: {}".format(REALM, sorted(realms)))
    realm = realms[REALM]
    people = sum(not u.get("serviceAccountClientId") for u in realm.get("users") or [])
    if not realm.get("clients"):
        sys.exit("Keycloak's export has no clients in realm " + REALM)
    return {"people": people, "clients": len(realm["clients"]), "organizations": len(realm.get("organizations") or [])}


def copy_proxy_database():
    """SQLite's own backup, which is consistent while Nginx Proxy Manager is running."""
    source, target = PROXY / "data/database.sqlite", WORK / "proxy-database.sqlite"
    if not source.exists():
        return None
    old = sqlite3.connect("file:{}?mode=ro".format(source), uri=True, timeout=30)
    new = sqlite3.connect(str(target))
    with new:
        old.backup(new)
    if new.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        sys.exit("the copy of Nginx Proxy Manager's database is damaged")
    hosts = new.execute("SELECT count(*) FROM proxy_host WHERE is_deleted = 0").fetchone()[0]
    new.close()
    old.close()
    return target, {"proxy_hosts": hosts}


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def main():
    os.umask(0o077)
    content = {"keycloak": keycloak_summary()}
    add = [(WORK / "keycloak", "keycloak")]
    # Secrets are mounted through links; take the values, not the links.
    for path in sorted(SECRETS.glob("*/[!.]*")):
        add.append((path.resolve(), "secrets/{}/{}".format(path.parent.name, path.name)))
    proxy = copy_proxy_database()
    if proxy:
        content["proxy_manager"] = proxy[1]
        add.append((proxy[0], "proxy-manager/data/database.sqlite"))
        for entry in sorted((PROXY / "data").iterdir()):
            if entry.name not in ("logs", "database.sqlite", "database.sqlite-wal", "database.sqlite-shm"):
                add.append((entry, "proxy-manager/data/" + entry.name))
        add.append((PROXY / "letsencrypt", "proxy-manager/letsencrypt"))

    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    final = BACKUPS / "{}-{}.tar.gz".format(NAMESPACE, stamp)
    partial = BACKUPS / (".partial-" + final.name)
    for left_over in BACKUPS.glob(".partial-*"):
        left_over.unlink()
    manifest = WORK / "manifest.json"
    manifest.write_text(json.dumps({"namespace": NAMESPACE, "created": stamp + "Z", "content": content,
                                    "keycloak_image": os.environ.get("KEYCLOAK_IMAGE")}, indent=2))
    with tarfile.open(partial, "w:gz") as tar:
        tar.add(manifest, "manifest.json")
        for source, name in add:
            tar.add(source, name)

    # Read it back, and compare the database with the copy Keycloak could read.
    with tarfile.open(partial) as tar:
        names = {m.name for m in tar}
        packed = hashlib.sha256(tar.extractfile("keycloak/database/keycloakdb.mv.db").read()).hexdigest()
    if packed != sha256(WORK / "keycloak/database/keycloakdb.mv.db") or (proxy and "proxy-manager/letsencrypt" not in names):
        sys.exit("the finished file does not match what went in")
    partial.rename(final)

    files = sorted(BACKUPS.glob(NAMESPACE + "-*.tar.gz"))
    for old in files[:-KEEP]:
        old.unlink()
    print("{}  {:.1f} MB  {}".format(final.name, final.stat().st_size / 1e6, json.dumps(content)))
    print("{} backup(s) kept".format(min(len(files), KEEP)))


if __name__ == "__main__":
    main()
