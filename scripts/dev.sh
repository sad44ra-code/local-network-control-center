#!/usr/bin/env bash
# Run the dashboard in development mode against config/lncc.toml.
set -euo pipefail
cd "$(dirname -- "$0")/.."
export LNCC_CONFIG="${LNCC_CONFIG:-$PWD/config/lncc.toml}"
exec .venv/bin/python -m lncc.cli serve "$@"
