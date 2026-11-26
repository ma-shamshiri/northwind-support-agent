#!/usr/bin/env bash
# The local Kubernetes cluster (k3d: k3s in Docker, decision 46).
#
#   deploy/k8s/cluster.sh up       create the cluster (once)
#   deploy/k8s/cluster.sh images   build the five images, tagged with the current commit,
#                                  and import them into it (deploy.sh deploys that tag)
#   deploy/k8s/cluster.sh down     delete the cluster and everything in it
#
# Everything is bound to 127.0.0.1: the ingress on 8080, LiveKit's media on 7881/tcp
# and 7882/udp (voice calls), and the Kubernetes API on 6550,
# as Compose binds its ports to loopback. One node only, and a hard memory cap on it,
# so the cluster cannot push the laptop into swap (sizing: docs/implementation-plan.md,
# milestone F). Images never leave the laptop: they are imported into the node, not
# pushed to a registry.
set -euo pipefail

CLUSTER=northwind
# Pinned by digest; the Kubernetes minor matches the kubectl in docs/development.md.
K3S_IMAGE="rancher/k3s:v1.36.6-k3s1@sha256:88d3fac10eb4a429d3c5275f4868fe4b13620f6bbca5bdb5dca0627ac76ae2a0"
MEMORY_CAP=5g
# Written into the frontend's browser code at build time (frontend/Dockerfile).
FRONTEND_API_URL=http://api.northwind.localhost:8080

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

up() {
  if k3d cluster list "$CLUSTER" >/dev/null 2>&1; then
    echo "Cluster $CLUSTER already exists."
    return
  fi
  # The node's disk is the laptop's whole disk, which is mostly other data. Kubelet's
  # defaults act on percentages of it (image clean-up above 85% used, eviction under
  # 10-15% free) and deleted the imported images, which can never be pulled again
  # (2026-11-22, disk 90% used). Clean-up only above 98-99% and eviction under 2 GiB
  # free leave the laptop's own space to the laptop.
  # k3s as shipped: Traefik (ingress), metrics-server (for the autoscaler), local-path
  # volumes, NetworkPolicy enforcement, and ServiceLB, which opens Traefik's port 80 on
  # the node for k3d's load balancer container to forward host port 8080 to.
  k3d cluster create "$CLUSTER" \
    --image "$K3S_IMAGE" \
    --servers 1 --agents 0 \
    --servers-memory "$MEMORY_CAP" \
    --api-port 127.0.0.1:6550 \
    --port "127.0.0.1:8080:80@loadbalancer" \
    --port "127.0.0.1:7881:7881/tcp@loadbalancer" \
    --port "127.0.0.1:7882:7882/udp@loadbalancer" \
    --k3s-arg "--kubelet-arg=image-gc-high-threshold=99@server:0" \
    --k3s-arg "--kubelet-arg=image-gc-low-threshold=98@server:0" \
    --k3s-arg "--kubelet-arg=eviction-hard=imagefs.available<2Gi,nodefs.available<2Gi@server:0" \
    --wait --timeout 180s
  kubectl config use-context "k3d-$CLUSTER"
  kubectl wait --for=condition=Ready node --all --timeout=120s
}

images() {
  cd "$repo_root"
  # A tag names exactly one commit, so a rollback (`kubectl rollout undo`) returns to
  # that commit's code: with one mutable tag it returned to the old pod template but
  # kept the new code (docs/game-days/03-rolling-update.md). Uncommitted changes would
  # make the tag lie, so the tree must be clean.
  if [ -n "$(git status --porcelain)" ]; then
    echo "Commit or stash your changes first: images are tagged with the commit." >&2
    exit 1
  fi
  local tag
  tag="$(git rev-parse --short=12 HEAD)"
  for name in api backoffice worker voice; do
    docker build --file "services/$name/Dockerfile" --build-arg "REVISION=$tag" \
      --tag "northwind-$name:$tag" .
  done
  docker build --build-arg "NEXT_PUBLIC_API_URL=$FRONTEND_API_URL" --build-arg "REVISION=$tag" \
    --tag "northwind-frontend:$tag" frontend
  k3d image import --cluster "$CLUSTER" \
    "northwind-api:$tag" "northwind-backoffice:$tag" "northwind-worker:$tag" \
    "northwind-voice:$tag" "northwind-frontend:$tag"
  # deploy.sh deploys the last tag built here unless IMAGE_TAG says otherwise.
  echo "$tag" >"$repo_root/deploy/k8s/.image-tag"
  echo "Images tagged $tag. Older tags stay in the node until its image clean-up or"
  echo "  docker exec k3d-$CLUSTER-server-0 crictl rmi --prune   (removes images no pod uses)"
}

down() {
  k3d cluster delete "$CLUSTER"
}

case "${1:-}" in
  up) up ;;
  images) images ;;
  down) down ;;
  *)
    echo "usage: $0 up|images|down" >&2
    exit 2
    ;;
esac
