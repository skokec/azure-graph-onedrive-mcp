#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON_BIN="${AZGRAPH_MCP_PYTHON:-python3}"

if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  echo "ERROR: Python interpreter not found: $PYTHON_BIN" >&2
  echo "Set AZGRAPH_MCP_PYTHON to the Python interpreter Hermes should use." >&2
  exit 127
fi
PYTHON_BIN_PATH="$(command -v "$PYTHON_BIN")"

# Ensure the Python MCP SDK exists in the selected Hermes environment.
if ! "$PYTHON_BIN_PATH" - <<'PY' >/dev/null 2>&1
import mcp
PY
then
  echo "[azure-graph-onedrive-mcp] Installing MCP SDK into $PYTHON_BIN_PATH environment..." >&2
  "$PYTHON_BIN_PATH" -m pip install 'mcp>=1.0.0'
fi

ENV_BIN="$(dirname "$PYTHON_BIN_PATH")"
export PATH="$ENV_BIN:$PATH"

AUTH_PROVIDER="${AZGRAPH_AUTH_PROVIDER:-az}"

# Azure CLI is only needed for AZGRAPH_AUTH_PROVIDER=az. The onedrive provider
# uses the local OAuth refresh-token cache instead, so do not spend minutes
# installing azure-cli on startup for that mode.
if [[ "$AUTH_PROVIDER" == "az" ]] && ! command -v az >/dev/null 2>&1; then
  echo "[azure-graph-onedrive-mcp] Azure CLI not found; installing azure-cli into $PYTHON_BIN_PATH environment..." >&2
  "$PYTHON_BIN_PATH" -m pip install 'azure-cli>=2.60.0,<3'
fi

export PYTHONPATH="$REPO_DIR${PYTHONPATH:+:$PYTHONPATH}"
exec "$PYTHON_BIN_PATH" -m azure_graph_onedrive_mcp.server
