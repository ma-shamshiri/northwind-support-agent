#!/usr/bin/env bash
# Deploys an overlay in order: namespace; Secrets from .env; settings and data layer;
# the migrate Job, then the setup Job, each to completion; then everything else.
#
#   deploy/k8s/deploy.sh [overlay]      (default: local; local-loadtest for the load
#                                        test; run from anywhere)
#   IMAGE_TAG=<commit> deploy/k8s/deploy.sh [overlay]
#
# Local overlays deploy the images of one commit: IMAGE_TAG, or the last tag built by
# `cluster.sh images` (deploy/k8s/.image-tag). The tag must be in the cluster's node.
#
# The applications never migrate a schema themselves, so the migrate Job finishes
# before any of them is applied. Safe to repeat: unchanged objects stay as they are,
# and both Jobs run again (they are idempotent).
set -euo pipefail

overlay="${1:-local}"
repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
dir="$repo_root/deploy/k8s/overlays/$overlay"
namespace=northwind

if [[ "$overlay" == local* ]] && [ "$(kubectl config current-context)" != k3d-northwind ]; then
  echo "The local overlay deploys to the k3d-northwind context only (deploy/k8s/cluster.sh up)." >&2
  exit 2
fi

# The rendered manifests hold no secret values (Secrets are not in Kustomize).
rendered="$(mktemp)"
wrapper=""
trap 'rm -f "$rendered"; [ -z "$wrapper" ] || rm -rf "$wrapper"' EXIT
if [[ "$overlay" == local* ]]; then
  tag="${IMAGE_TAG:-$(cat "$repo_root/deploy/k8s/.image-tag" 2>/dev/null || true)}"
  if [ -z "$tag" ]; then
    echo "No image tag: run deploy/k8s/cluster.sh images, or set IMAGE_TAG." >&2
    exit 2
  fi
  for name in api backoffice worker voice frontend; do
    if ! docker exec k3d-northwind-server-0 crictl inspecti "docker.io/library/northwind-$name:$tag" >/dev/null 2>&1; then
      echo "northwind-$name:$tag is not in the cluster: deploy/k8s/cluster.sh images at that commit." >&2
      exit 2
    fi
  done
  echo "== Images: tag $tag"
  # A Kustomization around the overlay that only sets the tag: the overlays stay free
  # of a value that changes with every build. Inside deploy/k8s, because Kustomize
  # loads resources by relative path.
  wrapper="$(mktemp -d "$repo_root/deploy/k8s/.render-XXXXXX")"
  {
    echo "apiVersion: kustomize.config.k8s.io/v1beta1"
    echo "kind: Kustomization"
    echo "resources: [../overlays/$overlay]"
    echo "images:"
    for name in api backoffice worker voice frontend; do
      echo "  - {name: northwind-$name, newTag: \"$tag\"}"
    done
  } >"$wrapper/kustomization.yaml"
  kubectl kustomize "$wrapper" >"$rendered"
else
  kubectl kustomize "$dir" >"$rendered"
fi

wait_for_job() {
  local job="$1" succeeded failed
  for _ in $(seq 1 120); do
    succeeded="$(kubectl -n "$namespace" get job "$job" -o jsonpath='{.status.succeeded}')"
    failed="$(kubectl -n "$namespace" get job "$job" \
      -o jsonpath='{.status.conditions[?(@.type=="Failed")].status}')"
    if [ "$succeeded" = 1 ]; then
      echo "job/$job complete"
      return 0
    fi
    if [ "$failed" = True ]; then
      echo "job/$job failed; its logs:" >&2
      kubectl -n "$namespace" logs "job/$job" --all-containers --prefix >&2 || true
      return 1
    fi
    sleep 5
  done
  echo "job/$job did not finish in 10 minutes" >&2
  return 1
}

echo "== Namespace and Secrets from .env"
# The Secrets need the namespace, and Postgres needs its Secret.
kubectl apply -f "$repo_root/deploy/k8s/base/namespace.yaml"
(cd "$repo_root" && uv run --quiet python deploy/k8s/create_secrets.py --namespace "$namespace")

echo "== Settings and data layer"
kubectl apply -f "$rendered" --selector 'northwind.io/stage notin (migrate,setup,app)'
kubectl -n "$namespace" rollout status statefulset --selector northwind.io/stage=data --timeout=300s

for stage in migrate setup; do
  echo "== Job $stage"
  kubectl -n "$namespace" delete job --selector "northwind.io/stage=$stage" --ignore-not-found --wait=true
  kubectl apply -f "$rendered" --selector "northwind.io/stage=$stage"
  wait_for_job "$stage"
done

echo "== Applications"
kubectl apply -f "$rendered"
if kubectl -n "$namespace" get deployment --selector northwind.io/stage=app -o name | grep -q .; then
  kubectl -n "$namespace" rollout status deployment --selector northwind.io/stage=app --timeout=300s
fi
kubectl -n "$namespace" get pods
