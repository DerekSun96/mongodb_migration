#!/usr/bin/env sh

set -eu

IMAGE_NAME="${IMAGE_NAME:-mongo-migrator:latest}"
WORKDIR="${WORKDIR:-$(pwd)}"
MODE="${MIGRATOR_MODE:-mongo-to-mongo}"

mkdir -p "${WORKDIR}/logs"

exec docker run --rm \
  --user "$(id -u):$(id -g)" \
  -v "${WORKDIR}/config:/app/config" \
  -v "${WORKDIR}/logs:/app/logs" \
  "${IMAGE_NAME}" \
  "${MODE}" \
  "$@"
