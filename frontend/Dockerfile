# syntax=docker/dockerfile:1
# The frontend image (customer view and operator console). Build from frontend/:
#   docker build --build-arg NEXT_PUBLIC_API_URL=http://api.northwind.localhost:8080 \
#     -t northwind-frontend frontend
# NEXT_PUBLIC_API_URL is written into the browser code at build time, so an image
# belongs to one API address. In the cloud plan Vercel builds the frontend itself
# (ADR 0010); this image is for the local cluster.

FROM node:24-trixie-slim@sha256:af02d57b57719b9657a45199a79264a9437940cd55b3c7b3fc99615654f124a0 AS build
# The same pnpm as package.json's packageManager and CI.
RUN npm install --global pnpm@11.15.1
WORKDIR /src
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
# The lockfile exactly, with the supply-chain settings of pnpm-workspace.yaml.
RUN --mount=type=cache,target=/root/.local/share/pnpm/store \
    pnpm install --frozen-lockfile
COPY next.config.ts next-env.d.ts tsconfig.json ./
COPY src src
ARG NEXT_PUBLIC_API_URL
ENV NEXT_PUBLIC_API_URL=${NEXT_PUBLIC_API_URL} \
    NEXT_TELEMETRY_DISABLED=1
RUN test -n "$NEXT_PUBLIC_API_URL" && pnpm build

# Distroless: Node.js and nothing else (no shell, no package manager), as user nonroot.
FROM gcr.io/distroless/nodejs24-debian13:nonroot@sha256:6abfcb367ebc291572c774c1592a986be2ab26a2486f73093401327495a5962a
WORKDIR /app
COPY --from=build --chown=nonroot:nonroot /src/.next/standalone ./
COPY --from=build --chown=nonroot:nonroot /src/.next/static .next/static
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    HOSTNAME=0.0.0.0 \
    PORT=3000
EXPOSE 3000
# The base image's nonroot user, by number: Kubernetes can verify runAsNonRoot only for
# a numeric user.
USER 65532:65532
# The image's entrypoint is node.
CMD ["server.js"]
