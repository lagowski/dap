# syntax=docker/dockerfile:1.7

# ---------------------------------------------------------------------------
# dap-run (#1094): "run it yourself" with one docker command.
#
#   docker run --rm -p 8080:8080 -e ANTHROPIC_API_KEY=... \
#       -v ./bundle.zip:/bundle.zip ghcr.io/lagowski/dap-run:<version>
#
# A thin layer over the all-in-one DAP image (the root Dockerfile) of the SAME
# version: engine + dashboard in one container, SQLite under /data, no
# Postgres. Only the dashboard port (8080) is published; the engine listens on
# 127.0.0.1 inside the container and the dashboard proxies it. A login is
# generated on first start and printed. No telemetry, nothing calls our servers.
#
# The base is multi-arch (amd64 + arm64), so this image is too: the layer adds
# a script and one directory, so an arm64 build under QEMU takes seconds.
#
# Build locally:
#   docker build -t dap-base .
#   docker build -f docker/dap-run/Dockerfile --build-arg DAP_BASE_IMAGE=dap-base -t dap-run .
# ---------------------------------------------------------------------------

ARG DAP_BASE_IMAGE=ghcr.io/lagowski/dap:latest
FROM ${DAP_BASE_IMAGE}

ENV DAP_DATA_DIR=/data \
    DAP_DB_PATH=/data/state.db \
    DAP_RUN_PORT=8080 \
    NEXT_TELEMETRY_DISABLED=1 \
    DO_NOT_TRACK=1

COPY --chmod=0755 docker/dap-run/entrypoint.sh /usr/local/bin/dap-run-entrypoint.sh

# Where a pipeline's own files go when the user mounts a folder (-v ./work:/work).
# Created writable for the image's non-root user so an unmounted run works too.
USER root
RUN install -d -o dap -g dap /work
USER dap
WORKDIR /work

EXPOSE 8080

LABEL org.opencontainers.image.title="dap-run" \
      org.opencontainers.image.description="Run a DAP pipeline bundle locally: one container, SQLite, your own provider key" \
      org.opencontainers.image.source="https://github.com/lagowski/dap" \
      org.opencontainers.image.licenses="MIT"

ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/dap-run-entrypoint.sh"]
