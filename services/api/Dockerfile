# syntax=docker/dockerfile:1
# The API image. Build from the repository root:
#   docker build -f services/api/Dockerfile -t northwind-api .
# Also runs the API's one-off commands in Kubernetes Jobs: Alembic migrations (needs the
# root pyproject.toml and services/api/migrations), setup-checkpoints, create-operator
# and knowledge ingestion (needs knowledge_base/).

# uv only in the build stage. Base images are pinned by digest; the tags say what the
# digests are, for people and for update tools.
FROM ghcr.io/astral-sh/uv:0.13.7@sha256:96f40d3904aad8d0bd010539001d36c8e2188b981e1334471a90c4a1d93bb490 AS uv

FROM python:3.12-slim-trixie@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b AS build
COPY --from=uv /uv /usr/local/bin/uv
# Bytecode compiled at build time, because the root filesystem is read-only at run
# time; files copied rather than linked from the cache; the image's own Python.
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /src
# Dependencies first, in their own layer: it is rebuilt only when the lockfile or a
# member's dependencies change. uv needs every workspace member's pyproject.toml to
# read the workspace, even for one package.
COPY pyproject.toml uv.lock .python-version ./
COPY packages/agent_core/pyproject.toml packages/agent_core/
COPY packages/knowledge/pyproject.toml packages/knowledge/
COPY packages/observability/pyproject.toml packages/observability/
COPY services/api/pyproject.toml services/api/
COPY services/backoffice/pyproject.toml services/backoffice/
COPY services/worker/pyproject.toml services/worker/
COPY services/voice/pyproject.toml services/voice/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --package northwind-api --no-install-workspace
# Then our own packages, installed as regular (non-editable) packages, so the final
# image needs no source tree.
COPY packages packages
COPY services/api services/api
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --package northwind-api --no-editable

FROM python:3.12-slim-trixie@sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b
# Debian's security fixes released since the base image (the scan in CI fails on a
# fixable HIGH or CRITICAL issue; the base image can lag by weeks). The cost: a rebuild
# picks up the day's updates, so two builds of one commit may differ in OS packages.
# No package installer in the final image: the environment is complete, and pip would
# only be something to patch.
RUN apt-get update \
    && apt-get upgrade --yes --no-install-recommends \
    && rm -rf /var/lib/apt/lists/* \
    && rm -rf /usr/local/bin/pip* /usr/local/lib/python3.12/site-packages/pip* \
    && groupadd --gid 10001 app \
    && useradd --uid 10001 --gid 10001 --no-create-home --home-dir /nonexistent \
        --shell /usr/sbin/nologin app
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY pyproject.toml ./
COPY services/api/migrations services/api/migrations
COPY knowledge_base knowledge_base
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
USER 10001:10001
EXPOSE 8000
# The commit the image was built from (deploy/k8s/cluster.sh images passes it), so
# `docker inspect` tells which code a pod runs. Last, so it never invalidates the
# cached layers above.
ARG REVISION=unknown
LABEL org.opencontainers.image.revision=$REVISION
# Graceful shutdown (ADR 0005): uvicorn waits up to 10 s for open responses (stream
# clients resume elsewhere with Last-Event-ID), then the app waits
# SHUTDOWN_GRACE_SECONDS for running turns. Kubernetes adds --proxy-headers and
# --forwarded-allow-ips for its ingress.
CMD ["uvicorn", "--factory", "northwind_api.main:create_app", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "10"]
