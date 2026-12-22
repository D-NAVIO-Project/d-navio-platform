#!/usr/bin/env bash
# Smoke test for the platform services that T4.2 (DML/FRS) depends on.
# (T4.2 runs its own Postgres and MongoDB; those are not tested here.)
#
# Exercises the same path a T4.2 pod uses — from throwaway pods inside the
# namespace, reading credentials only from the platform Secret:
#   - Kafka on kafka:9092 (SASL_PLAINTEXT / OAUTHBEARER) as svc-dml and
#     svc-frs, including what the access rules must refuse them
# plus deployment health, hook Jobs, memory limits, Secrets, topics, retention.
#
# Leaves no data behind: Kafka traffic goes to a temporary topic, deleted at
# the end.
#
# Usage: scripts/tests/t42-integration-smoke.sh [namespace]   (default dnavio-dev)
# Needs kubectl with admin access to the namespace. Exits 1 if any check fails.

set -uo pipefail

NS="${1:-dnavio-dev}"
REALM="${REALM:-d-navio}"
RUN_ID="$(date +%s)"
TOPIC="dnavio.test.smoke-${RUN_ID}"
PASSED=0
FAILED=0
FAILURES=()
WORK="$(mktemp -d)"
KAFKA_IMAGE="$(kubectl get deploy kafka -n "$NS" \
  -o jsonpath='{.spec.template.spec.containers[0].image}' 2>/dev/null)"
KAFKA_IMAGE="${KAFKA_IMAGE:-confluentinc/cp-kafka:7.8.3}"

pass() { PASSED=$((PASSED + 1)); printf '  PASS  %s\n' "$1"; }
fail() { FAILED=$((FAILED + 1)); FAILURES+=("$1"); printf '  FAIL  %s\n' "$1"; }
section() { printf '\n== %s ==\n' "$1"; }

# Kafka's admin tools run in a pod of their own, with the platform's tooling identity.
# Never inside the broker's container: each tool is a second JVM within the broker's
# memory limit, which can get the broker itself killed.
ADMIN_POD="smoke-admin-${RUN_ID}"
kafka_admin() {
  local tool="$1"; shift
  kubectl exec -n "$NS" "$ADMIN_POD" -- "$tool" --bootstrap-server kafka:9092 \
    --command-config /tmp/client.properties "$@" 2>/dev/null
}
start_admin_pod() {
  render "$ADMIN_POD" <<'YAML' | kubectl apply -n "$NS" -f - >/dev/null || return 1
apiVersion: v1
kind: Pod
metadata:
  name: __NAME__
  labels:
    dnavio.smoke/run: "__RUN__"
spec:
  restartPolicy: Never
  enableServiceLinks: false
  automountServiceAccountToken: false
  activeDeadlineSeconds: 1200
  containers:
    - name: admin
      image: __KAFKA_IMAGE__
      imagePullPolicy: IfNotPresent
      resources:
        requests: { memory: 128Mi }
        limits: { memory: 384Mi }
      env:
        - { name: KAFKA_HEAP_OPTS, value: "-Xmx128m" }
        - name: CLIENT_SECRET
          valueFrom: { secretKeyRef: { name: keycloak-client-secrets, key: dnavio-api-secret } }
      command:
        - /bin/bash
        - -c
        - |
          cat > /tmp/client.properties <<EOF
          security.protocol=SASL_PLAINTEXT
          sasl.mechanism=OAUTHBEARER
          sasl.login.callback.handler.class=org.apache.kafka.common.security.oauthbearer.secured.OAuthBearerLoginCallbackHandler
          sasl.oauthbearer.token.endpoint.url=http://keycloak:8080/realms/__REALM__/protocol/openid-connect/token
          sasl.jaas.config=org.apache.kafka.common.security.oauthbearer.OAuthBearerLoginModule required clientId="dnavio-api" clientSecret="${CLIENT_SECRET}" ;
          EOF
          touch /tmp/ready
          exec sleep 1200
      readinessProbe:
        exec: { command: [test, -f, /tmp/ready] }
        periodSeconds: 1
YAML
  kubectl wait pod "$ADMIN_POD" -n "$NS" --for=condition=Ready --timeout=90s >/dev/null 2>&1
}

cleanup() {
  kafka_admin kafka-topics --delete --topic "$TOPIC" >/dev/null 2>&1
  kubectl delete pod -n "$NS" -l "dnavio.smoke/run=${RUN_ID}" \
    --ignore-not-found --wait=false >/dev/null 2>&1
  rm -rf "$WORK"
}
trap cleanup EXIT

# Fill the placeholders of a pod manifest read from stdin.
render() {
  sed -e "s|__NAME__|$1|g" -e "s|__CLIENT__|${2:-}|g" -e "s|__NEGATIVE__|${3:-0}|g" \
      -e "s|__RUN__|${RUN_ID}|g" -e "s|__TOPIC__|${TOPIC}|g" \
      -e "s|__REALM__|${REALM}|g" -e "s|__KAFKA_IMAGE__|${KAFKA_IMAGE}|g" \
      -e "s|__FORBIDDEN__|${4:-}|g"
}

# run_pod NAME < manifest-file — waits for the pod to finish and relays its
# "CHECK PASS|FAIL <text>" and "INFO <text>" lines.
run_pod() {
  local name="$1" phase="" waited=0 logs line saw_fail=0
  if ! kubectl apply -n "$NS" -f - >/dev/null; then
    fail "$name: pod could not be created"
    return
  fi
  while [ "$waited" -lt 300 ]; do
    phase="$(kubectl get pod "$name" -n "$NS" -o jsonpath='{.status.phase}' 2>/dev/null)"
    case "$phase" in Succeeded|Failed) break ;; esac
    sleep 3
    waited=$((waited + 3))
  done
  logs="$(kubectl logs "$name" -n "$NS" 2>&1)"
  while IFS= read -r line; do
    case "$line" in
      "CHECK PASS "*) pass "${line#CHECK PASS }" ;;
      "CHECK FAIL "*) fail "${line#CHECK FAIL }"; saw_fail=1 ;;
      "INFO "*) printf '        %s\n' "${line#INFO }" ;;
    esac
  done <<< "$logs"
  if [ "$phase" != "Succeeded" ] && [ "$saw_fail" -eq 0 ]; then
    fail "$name: pod ended in phase '${phase:-timeout}' (last log lines below)"
    printf '%s\n' "$logs" | tail -15 | sed 's/^/        /'
  fi
}

printf 'T4.2 integration smoke test — namespace %s, run %s\n' "$NS" "$RUN_ID"

# ---------------------------------------------------------------------------
section "Deployments ready"
for d in keycloak kafka gateway; do
  if kubectl rollout status "deployment/$d" -n "$NS" --timeout=120s >/dev/null 2>&1; then
    pass "$d rolled out and ready"
  else
    fail "$d is not ready"
  fi
done

section "Hook jobs completed"
for j in keycloak-realm-bootstrap kafka-topics-init kafka-acls-init; do
  if [ "$(kubectl get job "$j" -n "$NS" -o jsonpath='{.status.succeeded}' 2>/dev/null)" = "1" ]; then
    pass "$j succeeded"
  else
    fail "$j has not succeeded (kubectl logs job/$j -n $NS)"
  fi
done

section "Memory limits"
for d in keycloak kafka gateway; do
  lim="$(kubectl get deploy "$d" -n "$NS" \
    -o jsonpath='{.spec.template.spec.containers[0].resources.limits.memory}' 2>/dev/null)"
  if [ -n "$lim" ]; then pass "$d limited to $lim"; else fail "$d has no memory limit"; fi
done

section "Secrets (keys only — values are never printed)"
check_keys() {
  local secret="$1"; shift
  local keys k
  keys=" $(kubectl get secret "$secret" -n "$NS" \
    -o go-template='{{range $k, $v := .data}}{{$k}} {{end}}' 2>/dev/null) "
  for k in "$@"; do
    case "$keys" in
      *" $k "*) pass "$secret has $k" ;;
      *) fail "$secret is missing $k" ;;
    esac
  done
}
check_keys dnavio-component-credentials svc-dml-client-id svc-dml-client-secret \
  svc-frs-client-id svc-frs-client-secret

section "Topics and retention"
start_admin_pod || fail "the pod for Kafka's admin tools did not start"
topics="$(kafka_admin kafka-topics --list)"
for t in dnavio.dml.telemetry.raw dnavio.dml.telemetry.normalized dnavio.dml.deadletter \
         dnavio.frs.failures.reported dnavio.frs.hydra.probability-update \
         dnavio.hydra.riskscores dnavio.frs.incidents.cyber dnavio.ops.admin-audit \
         dnavio.test.connection; do
  # Capture-then-match, never `cmd | grep -q`: grep -q exits at the first
  # match, the writer gets SIGPIPE, and pipefail turns a match into a failure.
  if grep -qx "$t" <<< "$topics"; then pass "topic $t exists"; else fail "topic $t missing"; fi
done
check_config() {
  local cfg
  cfg="$(kafka_admin kafka-configs --describe \
           --entity-type topics --entity-name "$1")"
  case "$cfg" in
    *"$2"*) pass "$1 has $2" ;;
    *) fail "$1 lacks $2" ;;
  esac
}
check_config dnavio.dml.telemetry.raw retention.bytes=536870912
check_config dnavio.frs.failures.reported retention.ms=-1

# ---------------------------------------------------------------------------
section "Kafka, as T4.2 would connect (OAUTHBEARER on kafka:9092)"
if kafka_admin kafka-topics --create \
     --topic "$TOPIC" --partitions 1 --replication-factor 1 >/dev/null; then
  printf '        temporary topic %s (deleted at the end)\n' "$TOPIC"
else
  fail "could not create temporary topic $TOPIC"
fi

kafka_pod() {
  # kafka_pod CLIENT NEGATIVE FORBIDDEN — NEGATIVE=1 also asserts that writing to
  # the admin-only topic is refused; FORBIDDEN is a topic it must not be able to
  # read (only read: a write that is wrongly accepted would reach real consumers).
  local name="smoke-kafka-${1#svc-}-${RUN_ID}"
  render "$name" "$1" "$2" "${3:-}" > "$WORK/$name.yaml" <<'YAML'
apiVersion: v1
kind: Pod
metadata:
  name: __NAME__
  labels:
    dnavio.smoke/run: "__RUN__"
spec:
  restartPolicy: Never
  enableServiceLinks: false
  activeDeadlineSeconds: 240
  containers:
    - name: check
      image: __KAFKA_IMAGE__
      imagePullPolicy: IfNotPresent
      env:
        - name: CLIENT_ID
          valueFrom:
            secretKeyRef:
              name: dnavio-component-credentials
              key: __CLIENT__-client-id
        - name: CLIENT_SECRET
          valueFrom:
            secretKeyRef:
              name: dnavio-component-credentials
              key: __CLIENT__-client-secret
      command:
        - /bin/bash
        - -c
        - |
          cat > /tmp/client.properties <<EOF
          security.protocol=SASL_PLAINTEXT
          sasl.mechanism=OAUTHBEARER
          sasl.login.callback.handler.class=org.apache.kafka.common.security.oauthbearer.secured.OAuthBearerLoginCallbackHandler
          sasl.oauthbearer.token.endpoint.url=http://keycloak:8080/realms/__REALM__/protocol/openid-connect/token
          sasl.jaas.config=org.apache.kafka.common.security.oauthbearer.OAuthBearerLoginModule required clientId="${CLIENT_ID}" clientSecret="${CLIENT_SECRET}" ;
          EOF
          limits=(--producer-property max.block.ms=20000 --producer-property delivery.timeout.ms=30000
                  --producer-property request.timeout.ms=15000)
          rc=0
          marker="smoke-${CLIENT_ID}-__RUN__"
          out=$(echo "$marker" | kafka-console-producer --bootstrap-server kafka:9092 \
                  --producer.config /tmp/client.properties --topic __TOPIC__ "${limits[@]}" 2>&1)
          if echo "$out" | grep -q 'Exception'; then
            echo "CHECK FAIL kafka[${CLIENT_ID}]: produce failed: $(echo "$out" | grep 'Exception' | head -2 | tr '\n' ' ')"
            rc=1
          else
            echo "CHECK PASS kafka[${CLIENT_ID}]: Keycloak token accepted, produced over kafka:9092"
          fi
          got=$(kafka-console-consumer --bootstrap-server kafka:9092 \
                  --consumer.config /tmp/client.properties --topic __TOPIC__ --from-beginning \
                  --max-messages 10 --timeout-ms 20000 --group "test-smoke-${CLIENT_ID}-__RUN__" 2>&1)
          if echo "$got" | grep -q "$marker"; then
            echo "CHECK PASS kafka[${CLIENT_ID}]: consumed its own message back (consumer group)"
          else
            echo "CHECK FAIL kafka[${CLIENT_ID}]: own message not consumed: $(echo "$got" | grep 'Exception' | head -2 | tr '\n' ' ')"
            rc=1
          fi
          if [ "__NEGATIVE__" = "1" ]; then
            deny=$(echo "must-be-denied" | kafka-console-producer --bootstrap-server kafka:9092 \
                     --producer.config /tmp/client.properties --topic dnavio.ops.admin-audit "${limits[@]}" 2>&1)
            if echo "$deny" | grep -qE 'TopicAuthorizationException|TOPIC_AUTHORIZATION_FAILED|Not authorized'; then
              echo "CHECK PASS kafka[${CLIENT_ID}]: ACL enforced, write to dnavio.ops.admin-audit denied as User:${CLIENT_ID}"
            else
              echo "CHECK FAIL kafka[${CLIENT_ID}]: write to the admin-only topic was NOT denied"
              rc=1
            fi
          fi
          if [ -n "__FORBIDDEN__" ]; then
            out=$(kafka-console-consumer --bootstrap-server kafka:9092 --consumer.config /tmp/client.properties \
                    --topic __FORBIDDEN__ --max-messages 1 --timeout-ms 15000 --group "test-smoke-${CLIENT_ID}-__RUN__" 2>&1)
            if echo "$out" | grep -qE 'TopicAuthorizationException|Not authorized to access topics'; then
              echo "CHECK PASS kafka[${CLIENT_ID}]: reading __FORBIDDEN__ is refused"
            else
              echo "CHECK FAIL kafka[${CLIENT_ID}]: reading __FORBIDDEN__ was NOT refused"
              rc=1
            fi
          fi
          exit $rc
YAML
  run_pod "$name" < "$WORK/$name.yaml"
}
# In mode "protected" only the admin topic has rules (docs/operations/topic-access.md).
mode="$(kubectl get configmap kafka-access -n "$NS" -o go-template='{{index .data "access.json"}}' 2>/dev/null \
  | sed -n 's/.*"mode": "\([a-z]*\)".*/\1/p')"
printf '        access rules: mode %s\n' "${mode:-unknown}"
case "$mode" in
  rules|strict) kafka_pod svc-dml 1 dnavio.frs.failures.reported
                kafka_pod svc-frs 0 dnavio.dml.telemetry.raw ;;
  *) kafka_pod svc-dml 1; kafka_pod svc-frs 0 ;;
esac

# ---------------------------------------------------------------------------
printf '\n== Result: %d passed, %d failed ==\n' "$PASSED" "$FAILED"
if [ "$FAILED" -gt 0 ]; then
  printf '  - %s\n' "${FAILURES[@]}"
  exit 1
fi
