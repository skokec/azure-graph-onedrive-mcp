#!/usr/bin/env bash
set -euo pipefail
url="${1:-}"
printf '%s\n' "$url" >> /tmp/azure-graph-onedrive-mcp.browser-url
printf '[azure-graph-onedrive-mcp] Browser URL captured in /tmp/azure-graph-onedrive-mcp.browser-url\n' >&2
exit 0
