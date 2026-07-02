# Azure Graph OneDrive MCP

A small read-first MCP server for Microsoft Graph / OneDrive Business. It lets an MCP client list, search, inspect, read, and download selected OneDrive/SharePoint files without syncing the whole drive locally.

## Features

- Local stdio MCP server.
- No full-drive sync.
- On-demand file listing, metadata, search, text reads, and downloads.
- Two token providers:
  - `onedrive`: browser OAuth using the public **OneDrive Client for Linux** app ID.
  - `az`: Azure CLI token cache via `az account get-access-token`.
- Tokens are never printed by the MCP server; OAuth refresh tokens are stored in a local `0600` cache file.

## Tools

The server exposes these MCP tools:

- `verify_az_login`
- `graph_get`
- `resolve_personal_site`
- `list_site_drives`
- `list_onedrive_path`
- `get_onedrive_item`
- `search_onedrive`
- `read_onedrive_text_file`
- `download_onedrive_file`

## Install dependencies

Use the launcher; it bootstraps the MCP SDK into the selected Python environment and installs Azure CLI only when `AZGRAPH_AUTH_PROVIDER=az`.

```bash
./scripts/run_mcp.sh
```

By default the launcher uses `python3`. To pin a specific environment:

```bash
AZGRAPH_MCP_PYTHON=/path/to/python ./scripts/run_mcp.sh
```

## Configuration

Common environment variables:

```bash
AZGRAPH_AUTH_PROVIDER=onedrive          # onedrive or az
AZGRAPH_TENANT_ID=organizations         # tenant UUID, organizations, common, or consumers
AZGRAPH_SITE_HOST=contoso-my.sharepoint.com
AZGRAPH_PERSONAL_SITE_PATH=/personal/user_contoso_com
AZGRAPH_DEFAULT_LIBRARY=Documents       # often Documents or OneDrive
AZGRAPH_ONEDRIVE_TOKEN_CACHE=~/.config/azure-graph-onedrive-mcp/onedrive-oauth-token.json
```

If you already know the Graph drive ID, you can skip site/drive discovery:

```bash
AZGRAPH_DEFAULT_DRIVE_ID=<drive-id>
```

## OneDrive OAuth login

The `onedrive` provider uses the public app ID used by OneDrive Client for Linux:

```text
d50ca740-c83f-4d1b-b616-12c519384f0c
```

Start browser login:

```bash
AZGRAPH_AUTH_PROVIDER=onedrive \
AZGRAPH_TENANT_ID=organizations \
python -m azure_graph_onedrive_mcp.login_onedrive_oauth --no-open-browser
```

The helper prints:

- `CALLBACK_PORT`
- `REDIRECT_URI`
- `AUTH_URL`

Open `AUTH_URL` in a browser. If the MCP server is on a remote machine, SSH-forward the printed callback port first:

```bash
ssh -N -L <CALLBACK_PORT>:localhost:<CALLBACK_PORT> user@host
```

After login, the helper writes the token cache. Do not commit or print that file.

## Azure CLI login

The `az` provider uses Azure CLI tokens instead of its own OAuth cache:

```bash
az login --tenant <tenant-id> --allow-no-subscriptions
```

Then start the server with:

```bash
AZGRAPH_AUTH_PROVIDER=az ./scripts/run_mcp.sh
```

Some tenants allow browser-based `az login` but block device-code flow. Avoid `--use-device-code` unless your organization allows it.

## Hermes registration example

```bash
hermes mcp add azure-graph-onedrive \
  --command /path/to/azure-graph-onedrive-mcp/scripts/run_mcp.sh \
  --env AZGRAPH_AUTH_PROVIDER=onedrive \
        AZGRAPH_TENANT_ID=organizations \
        AZGRAPH_SITE_HOST=contoso-my.sharepoint.com \
        AZGRAPH_PERSONAL_SITE_PATH=/personal/user_contoso_com \
        AZGRAPH_DEFAULT_LIBRARY=Documents \
        AZGRAPH_ONEDRIVE_TOKEN_CACHE=/home/user/.config/azure-graph-onedrive-mcp/onedrive-oauth-token.json
```

After changing MCP config, start a new Hermes session or run `/reload-mcp` if your Hermes surface supports it.

## Path model

For OneDrive Business, browser URLs often map to a SharePoint personal site:

```text
https://contoso-my.sharepoint.com/personal/user_contoso_com/...
```

Configure:

```bash
AZGRAPH_SITE_HOST=contoso-my.sharepoint.com
AZGRAPH_PERSONAL_SITE_PATH=/personal/user_contoso_com
```

Then list a drive-relative folder:

```text
list_onedrive_path(path="Projects")
```

## Safety notes

- This server is read-first. It does not sync or upload files.
- `download_onedrive_file` writes only the requested file to local disk.
- The default download directory is `./onedrive-downloads` unless `AZGRAPH_DOWNLOAD_DIR` is set.
- Keep token caches out of git.
