#!/usr/bin/env bash
# Checks the network policies (deploy/k8s/base/network-policies.yaml) from inside the
# cluster: a probe pod takes on a service's identity (its app.kubernetes.io/name
# label), tries connections that must succeed and connections that must fail, and the
# script exits 1 on any mismatch.
#
#   deploy/k8s/check-network-policies.sh
#
# The probe pods are never Ready (their readiness probe always fails), so no Service
# sends them traffic while they carry a service's label. They are deleted at the end.
# One check opens a TCP connection to api.openai.com:443 (no request is sent).
set -euo pipefail

namespace=northwind
image="busybox:1.37@sha256:a7dbc319b1438115a207e11930dc4bb3e643dcb3ec0bdd694bb36cd8fad289ec"
failures=0

# start_probe IDENTITY [NAMESPACE]
start_probe() {
  local identity="$1" ns="${2:-$namespace}" pod="netcheck-$1"
  kubectl -n "$ns" apply -f - >/dev/null <<EOF
apiVersion: v1
kind: Pod
metadata:
  name: $pod
  labels:
    app.kubernetes.io/name: $identity
    northwind.io/probe: "true"
spec:
  restartPolicy: Never
  automountServiceAccountToken: false
  terminationGracePeriodSeconds: 0
  securityContext:
    runAsNonRoot: true
    runAsUser: 65534
    seccompProfile:
      type: RuntimeDefault
  containers:
    - name: probe
      image: $image
      # Listens on 8080 so that connections to the probe itself can be checked.
      command: ["sh", "-c", "while true; do nc -l -p 8080 </dev/null; done & sleep 600"]
      readinessProbe:
        exec:
          command: ["false"]
      securityContext:
        allowPrivilegeEscalation: false
        readOnlyRootFilesystem: true
        capabilities:
          drop: [ALL]
      resources:
        requests: {cpu: 10m, memory: 8Mi}
        limits: {memory: 32Mi}
EOF
  kubectl -n "$ns" wait --for=jsonpath='{.status.phase}'=Running "pod/$pod" --timeout=60s >/dev/null
}

# check IDENTITY allow|deny HOST PORT [NAMESPACE of the probe]
check() {
  local identity="$1" expected="$2" host="$3" port="$4" ns="${5:-$namespace}" actual
  if kubectl -n "$ns" exec "netcheck-$identity" -- nc -w 3 "$host" "$port" </dev/null >/dev/null 2>&1; then
    actual=allow
  else
    actual=deny
  fi
  if [ "$actual" = "$expected" ]; then
    printf "ok    %-12s -> %-22s %-5s %s\n" "$identity" "$host:$port" "$expected"
  else
    printf "FAIL  %-12s -> %-22s expected %s, got %s\n" "$identity" "$host:$port" "$expected" "$actual"
    failures=$((failures + 1))
  fi
}

cleanup() {
  kubectl -n "$namespace" delete pod --selector northwind.io/probe=true --wait=false >/dev/null 2>&1 || true
  kubectl -n default delete pod --selector northwind.io/probe=true --wait=false >/dev/null 2>&1 || true
}
trap cleanup EXIT

identities=(api worker backoffice frontend grafana voice stranger)
for identity in "${identities[@]}"; do
  start_probe "$identity"
done
# A pod in another namespace, where no policy applies, so its own egress is open.
start_probe outsider default

check api allow postgres 5432
check api allow redis 6379
check api allow backoffice 8001
check api allow otel-collector 4318
check api allow api.openai.com 443
check api deny grafana 3000
check api deny tempo 4317

check worker allow backoffice 8001
check worker allow postgres 5432
check worker deny api 8000

check backoffice allow postgres 5432
check backoffice allow redis 6379
check backoffice deny api 8000
check backoffice deny api.openai.com 443

check frontend deny postgres 5432
check frontend deny redis 6379
check frontend deny backoffice 8001
check frontend deny api 8000
check frontend deny api.openai.com 443

check api allow livekit 7880

check voice allow livekit 7880
check voice allow livekit-media 7881
check voice allow api 8000
check voice deny postgres 5432
check voice deny backoffice 8001
check voice deny redis 6379

check frontend deny livekit 7880

check grafana allow prometheus 9090
check grafana allow tempo 3200
check grafana deny postgres 5432

# A pod with no role at all: everything closed.
check stranger deny postgres 5432
check stranger deny redis 6379
check stranger deny backoffice 8001
check stranger deny api 8000
check stranger deny otel-collector 4318
check stranger deny livekit 7880
# Only the default deny closes these: every path above is also closed by the source's
# egress rules (allow-dns makes every pod in the namespace egress-isolated) or the
# destination's ingress rules. A pod no ingress rule selects, here the stranger, is
# reachable from other namespaces without it. Found by removing the default deny,
# which the other checks did not notice. The outsider reaching the stranger's own
# port proves the outsider's connections work at all.
stranger_ip="$(kubectl -n "$namespace" get pod netcheck-stranger -o jsonpath='{.status.podIP}')"
check outsider allow "$(kubectl -n default get pod netcheck-outsider -o jsonpath='{.status.podIP}')" 8080 default
check outsider deny "$stranger_ip" 8080 default

if [ "$failures" -gt 0 ]; then
  echo "$failures check(s) failed" >&2
  exit 1
fi
echo "all checks passed"
