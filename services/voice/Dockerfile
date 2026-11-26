# syntax=docker/dockerfile:1
# The voice worker image (LiveKit Agents, ADR 0009). Build from the repository root:
#   docker build -f services/voice/Dockerfile -t northwind-voice .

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
    uv sync --frozen --no-dev --package northwind-voice --no-install-workspace
# Then our own packages, installed as regular (non-editable) packages, so the final
# image needs no source tree.
COPY packages packages
COPY services/voice services/voice
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --package northwind-voice --no-editable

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
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
USER 10001:10001
# LiveKit Agents' own health server: GET / is 503 while LiveKit is unreachable.
# The Silero voice-activity model ships inside its package, so nothing is downloaded
# at start. Job processes: one idle per CPU of the container's limit.
EXPOSE 8081
# The commit the image was built from (deploy/k8s/cluster.sh images passes it), so
# `docker inspect` tells which code a pod runs. Last, so it never invalidates the
# cached layers above.
ARG REVISION=unknown
LABEL org.opencontainers.image.revision=$REVISION
CMD ["northwind-voice", "start"]
