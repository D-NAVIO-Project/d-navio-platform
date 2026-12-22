#!/usr/bin/env bash
# The platform's backups: make, list, copy, check and restore them. Run it on the
# VM, with kubectl access to the namespace. See docs/operations/backup.md.
#
#   scripts/operations/backup.sh now     dnavio-dev              make one now
#   scripts/operations/backup.sh list    dnavio-dev              what there is
#   scripts/operations/backup.sh get     dnavio-dev [file]       copy one to this folder
#   scripts/operations/backup.sh check   dnavio-dev dnavio-pilot fail if one is missing or old
#   scripts/operations/backup.sh restore dnavio-dev [file]       put Keycloak back to that moment
#
# Without a file, the newest one is used. A backup holds passwords (scrambled),
# client secrets and private keys: keep every copy private.
set -euo pipefail

usage() { sed -n '5,12p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
fail() { echo "Error: $*" >&2; exit 1; }

COMMAND="${1:-}"; NS="${2:-}"; FILE="${3:-}"
[ -n "$COMMAND" ] && [ -n "$NS" ] || usage
HELPER="platform-backup-helper-$$"

# A short-lived pod that can see the backups and, for a restore, Keycloak's volume.
start_helper() { # read-only? true|false, for Keycloak's volume
  local image
  image="$(kubectl get cronjob platform-backup -n "$NS" \
    -o jsonpath='{.spec.jobTemplate.spec.template.spec.containers[0].image}')" || fail "no backups set up in $NS"
  trap 'kubectl delete pod "$HELPER" -n "$NS" --now --ignore-not-found > /dev/null 2>&1 || true' EXIT
  kubectl apply -n "$NS" -f - > /dev/null <<YAML
apiVersion: v1
kind: Pod
metadata:
  name: ${HELPER}
  labels: { app.kubernetes.io/component: backup-helper }
spec:
  restartPolicy: Never
  automountServiceAccountToken: false
  activeDeadlineSeconds: 1800
  containers:
    - name: helper
      image: ${image}
      command: ["sleep", "1800"]
      securityContext: { runAsUser: 0, allowPrivilegeEscalation: false }
      resources: { requests: { memory: 32Mi }, limits: { memory: 128Mi } }
      volumeMounts:
        - { name: backups, mountPath: /backups, readOnly: true }
        - { name: keycloak-data, mountPath: /keycloak, readOnly: $1 }
  volumes:
    - { name: backups, persistentVolumeClaim: { claimName: platform-backups } }
    - { name: keycloak-data, persistentVolumeClaim: { claimName: keycloak-data } }
YAML
  kubectl wait pod "$HELPER" -n "$NS" --for=condition=Ready --timeout=90s > /dev/null || fail "the helper pod did not start"
}
# -i only where something is piped in; otherwise it would swallow typed answers.
helper() { kubectl exec -n "$NS" "$HELPER" -- "$@"; }
helper_python() { kubectl exec -i -n "$NS" "$HELPER" -- python3 - "$@"; }

pick_file() { # sets FILE to the one asked for, or the newest
  local files
  files="$(helper sh -c 'cd /backups && ls -1 *.tar.gz 2>/dev/null' || true)"
  [ -n "$files" ] || fail "there are no backups in $NS yet"
  if [ -z "$FILE" ]; then
    FILE="$(tail -n1 <<< "$files")"
  else
    grep -Fxq -- "$FILE" <<< "$files" || fail "no backup '$FILE'. There are:"$'\n'"$files"
  fi
}

case "$COMMAND" in
  now)
    job="platform-backup-manual-$(date -u +%H%M%S)"
    kubectl create job "$job" --from=cronjob/platform-backup -n "$NS" > /dev/null
    echo "Making a backup of ${NS} (about a minute)..."
    for _ in $(seq 1 120); do
      state="$(kubectl get job "$job" -n "$NS" -o jsonpath='{.status.succeeded}/{.status.conditions[?(@.type=="Failed")].status}')"
      case "$state" in 1/*) break ;; */True) break ;; esac
      sleep 5
    done
    kubectl logs "job/$job" -n "$NS" --all-containers || true
    [ "${state%%/*}" = 1 ] || fail "the backup failed; look at: kubectl describe job $job -n $NS"
    kubectl delete job "$job" -n "$NS" > /dev/null
    ;;

  list)
    start_helper true
    helper_python <<'PY'
import json, pathlib, tarfile
files = sorted(pathlib.Path("/backups").glob("*.tar.gz"))
for f in files:
    with tarfile.open(f) as tar:
        content = json.load(tar.extractfile("manifest.json"))["content"]
    print("{}  {:5.1f} MB  {}".format(f.name, f.stat().st_size / 1e6, "  ".join(
        "{} {}".format(n, k.replace("_", " ")) for part in content.values() for k, n in part.items())))
print("{} backup(s)".format(len(files)))
PY
    ;;

  get)
    start_helper true
    pick_file
    [ ! -e "$FILE" ] || fail "$FILE is already in this folder"
    (umask 077; helper cat "/backups/$FILE" > "$FILE")
    want="$(helper sha256sum "/backups/$FILE" | cut -d' ' -f1)"
    echo "${want}  ${FILE}" | sha256sum --check --quiet || { rm -f "$FILE"; fail "the copy does not match; try again"; }
    echo "Copied ${FILE} to this folder. It holds secrets: move it somewhere safe and delete it here."
    ;;

  check)
    shift; problems=0
    for NS in "$@"; do
      last="$(kubectl get cronjob platform-backup -n "$NS" -o jsonpath='{.status.lastSuccessfulTime}' 2>/dev/null || true)"
      if [ -z "$last" ]; then
        echo "${NS}: no backup has succeeded yet"; problems=1
      else
        hours=$(( ($(date -u +%s) - $(date -u -d "$last" +%s)) / 3600 ))
        if [ "$hours" -gt 48 ]; then echo "${NS}: the last backup is ${hours} hours old"; problems=1
        else echo "${NS}: last backup ${hours} hours ago"; fi
      fi
    done
    exit "$problems"
    ;;

  restore)
    start_helper false
    pick_file
    echo "This puts Keycloak in ${NS} back to ${FILE}."
    echo "Accounts, passwords and settings changed since then are lost, and nobody can sign in for a minute or two."
    read -r -p "Type the namespace to continue: " answer
    [ "${answer//[[:space:]]/}" = "$NS" ] || fail "stopped, nothing was changed"

    kubectl scale deployment/keycloak -n "$NS" --replicas=0 > /dev/null
    # Whatever happens from here on, start Keycloak again.
    trap 'kubectl scale deployment/keycloak -n "$NS" --replicas=1 > /dev/null 2>&1 || true
          kubectl delete pod "$HELPER" -n "$NS" --now --ignore-not-found > /dev/null 2>&1 || true' EXIT
    kubectl wait pod -n "$NS" -l app.kubernetes.io/component=keycloak --for=delete --timeout=120s > /dev/null || fail "Keycloak did not stop"
    helper_python "$FILE" <<'PY'
import os, pathlib, sys, tarfile, time
folder = pathlib.Path("/keycloak/h2")
new = folder / "restored.partial"
folder.mkdir(exist_ok=True)
with tarfile.open("/backups/" + sys.argv[1]) as tar:
    data = tar.extractfile("keycloak/database/keycloakdb.mv.db").read()
new.write_bytes(data)
os.chown(new, 1000, 0)          # Keycloak's user
os.chmod(new, 0o644)
current = folder / "keycloakdb.mv.db"
if current.exists():            # keep what was there, in case this was a mistake
    kept = folder / time.strftime("before-restore-%Y%m%d-%H%M%S.mv.db", time.gmtime())
    current.rename(kept)
    print("The previous database is kept as h2/" + kept.name)
new.rename(current)
PY
    kubectl scale deployment/keycloak -n "$NS" --replicas=1 > /dev/null
    echo "Starting Keycloak..."
    kubectl rollout status deployment/keycloak -n "$NS" --timeout=5m > /dev/null
    # Started is not the same as working: wait until it answers.
    helper_python "$(kubectl get cronjob platform-backup -n "$NS" \
      -o jsonpath='{.spec.jobTemplate.spec.template.spec.containers[0].env[?(@.name=="REALM")].value}')" <<'PY' ||
import sys, time, urllib.request
for _ in range(100):
    try:
        urllib.request.urlopen("http://keycloak:8080/realms/" + sys.argv[1], timeout=3)
        sys.exit(0)
    except Exception:
        time.sleep(3)
sys.exit(1)
PY
      fail "Keycloak does not answer; see: kubectl logs deployment/keycloak -n $NS"
    echo "Restored from ${FILE}. Now run the Deploy pipeline, so that settings changed since then are applied again."
    ;;

  *) usage ;;
esac
