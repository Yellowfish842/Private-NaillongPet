#!/bin/sh
set -u
PROJECT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
exec "$PROJECT_DIR/nailongpet/launch.command" "$@"
