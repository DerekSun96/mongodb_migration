#!/usr/bin/env sh

set -eu

MODE="${MIGRATOR_MODE:-mongo-to-mongo}"

case "${1:-}" in
  mongo-to-mongo|mongo-to-postgres)
    MODE="$1"
    shift
    ;;
esac

if [ "$MODE" = "mongo-to-postgres" ]; then
  exec python -m mongo_to_postgres_migrator.cli "$@"
fi

exec python -m mongo_migrator.cli "$@"
