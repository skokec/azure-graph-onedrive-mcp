from __future__ import annotations

import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from . import oauth as onedrive_oauth

GRAPH_ROOT = "https://graph.microsoft.com/v1.0"
DEFAULT_TENANT = ""
DEFAULT_SITE_HOST = ""
DEFAULT_PERSONAL_SITE_PATH = ""
DEFAULT_LIBRARY = "Documents"

mcp = FastMCP(
    "azure-graph-onedrive",
    instructions=(
        "Read-first Microsoft Graph/OneDrive MCP server. Token provider is selected "
        "with AZGRAPH_AUTH_PROVIDER=az or onedrive. The onedrive provider uses the "
        "approved OneDrive Client for Linux public app and a local refresh-token cache."
    ),
)


class UserFacingError(RuntimeError):
    """Exception whose message is safe to return to the MCP caller."""


def sanitize(text: str) -> str:
    """Remove credential-like material from text before returning it."""
    text = re.sub(r"Bearer\s+[A-Za-z0-9._~+/=-]+", "Bearer [REDACTED]", text)
    text = re.sub(
        r'("access[Tt]oken"\s*:\s*")([^"]+)(")',
        r"\1[REDACTED]\3",
        text,
    )
    text = re.sub(
        r"('access[Tt]oken'\s*:\s*')([^']+)(')",
        r"\1[REDACTED]\3",
        text,
    )
    return text


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def tenant_id() -> str:
    return env("AZGRAPH_TENANT_ID", DEFAULT_TENANT)


def az_login_hint() -> str:
    tenant = tenant_id()
    if tenant:
        return f"az login --tenant {tenant} --allow-no-subscriptions"
    return "az login --allow-no-subscriptions"


def site_host_default() -> str:
    return env("AZGRAPH_SITE_HOST", DEFAULT_SITE_HOST)


def personal_site_path_default() -> str:
    return env("AZGRAPH_PERSONAL_SITE_PATH", DEFAULT_PERSONAL_SITE_PATH)


def default_library() -> str:
    return env("AZGRAPH_DEFAULT_LIBRARY", DEFAULT_LIBRARY)


def az_bin() -> str:
    configured = env("AZGRAPH_AZ_BIN")
    if configured:
        return configured
    found = shutil.which("az")
    if not found:
        raise UserFacingError(
            "Azure CLI (`az`) is not installed or not on PATH. The repo launcher "
            "scripts/run_mcp.sh can install azure-cli into the Hermes conda env, "
            "or install it manually and retry."
        )
    return found


def run_az(args: list[str], timeout: int = 90) -> str:
    command = [az_bin(), *args]
    proc_env = os.environ.copy()
    proc_env.setdefault("AZURE_CORE_NO_COLOR", "true")
    proc_env.setdefault("AZURE_CORE_ONLY_SHOW_ERRORS", "true")
    try:
        proc = subprocess.run(
            command,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            env=proc_env,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise UserFacingError(f"Azure CLI timed out after {timeout}s: {' '.join(command[:3])}") from exc
    except OSError as exc:
        raise UserFacingError(f"Could not execute Azure CLI: {exc}") from exc

    if proc.returncode != 0:
        stderr = sanitize(proc.stderr.strip())
        stdout = sanitize(proc.stdout.strip())
        detail = stderr or stdout or f"az exited with status {proc.returncode}"
        if "az login" in detail or "Please run" in detail or "not logged" in detail.lower():
            detail += f"\nRun: {az_login_hint()}"
        raise UserFacingError(detail)
    return proc.stdout


def get_access_token() -> str:
    provider = env("AZGRAPH_AUTH_PROVIDER", "az").lower()
    if provider in {"onedrive", "oauth", "abraunegg"}:
        try:
            return onedrive_oauth.get_access_token()
        except Exception as exc:
            raise UserFacingError(
                "OneDrive OAuth token provider failed. Run: "
                "python -m azure_graph_onedrive_mcp.login_onedrive_oauth --no-open-browser\n"
                f"Details: {sanitize(str(exc))}"
            ) from exc
    if provider != "az":
        raise UserFacingError("Unknown AZGRAPH_AUTH_PROVIDER. Use 'az' or 'onedrive'.")

    args = ["account", "get-access-token"]
    tenant = tenant_id()
    if tenant:
        args.extend(["--tenant", tenant])
    args.extend(
        [
            "--resource",
            "https://graph.microsoft.com/",
            "--query",
            "accessToken",
            "-o",
            "tsv",
        ]
    )
    token = run_az(args).strip()
    if not token or token.startswith("{"):
        raise UserFacingError("Azure CLI did not return a Graph access token. Re-run az login and retry.")
    return token


def graph_url(endpoint_or_url: str) -> str:
    value = endpoint_or_url.strip()
    if value.startswith("https://graph.microsoft.com/"):
        return value
    if not value.startswith("/"):
        value = "/" + value
    return GRAPH_ROOT + value


def graph_request(
    method: str,
    endpoint_or_url: str,
    body: bytes | None = None,
    extra_headers: dict[str, str] | None = None,
    timeout: int = 120,
) -> tuple[bytes, str, int, dict[str, str]]:
    token = get_access_token()
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }
    if body is not None:
        headers["Content-Type"] = "application/json"
    if extra_headers:
        headers.update(extra_headers)

    req = urllib.request.Request(
        graph_url(endpoint_or_url),
        data=body,
        headers=headers,
        method=method.upper(),
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read()
            content_type = resp.headers.get("content-type", "")
            return data, content_type, resp.status, dict(resp.headers.items())
    except urllib.error.HTTPError as exc:
        data = exc.read().decode("utf-8", "replace")
        raise UserFacingError(
            f"Graph API HTTP {exc.code} for {method.upper()} {endpoint_or_url}: {sanitize(data)}"
        ) from exc
    except urllib.error.URLError as exc:
        raise UserFacingError(f"Graph API request failed for {endpoint_or_url}: {exc}") from exc


def graph_get_json(endpoint_or_url: str, fetch_all: bool = False, max_pages: int = 10) -> dict[str, Any]:
    data, content_type, status, _headers = graph_request("GET", endpoint_or_url)
    if status == 204 or not data:
        return {}
    try:
        result: dict[str, Any] = json.loads(data.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise UserFacingError(
            f"Graph response was not JSON (content-type={content_type!r}, {len(data)} bytes)."
        ) from exc

    if fetch_all and isinstance(result.get("value"), list):
        combined = list(result["value"])
        next_link = result.get("@odata.nextLink")
        pages = 1
        while next_link and pages < max_pages:
            page = graph_get_json(next_link, fetch_all=False)
            combined.extend(page.get("value", []))
            next_link = page.get("@odata.nextLink")
            pages += 1
        result["value"] = combined
        result["_pagesFetched"] = pages
        if next_link:
            result["_truncatedNextLink"] = next_link
            result.pop("@odata.nextLink", None)
    return result


def normalize_drive_path(path: str | None) -> str:
    if not path:
        return ""
    path = path.strip()
    if path in {"", "/"}:
        return ""
    return path.strip("/")


def encode_path_segments(path: str) -> str:
    normalized = normalize_drive_path(path)
    if not normalized:
        return ""
    return "/".join(urllib.parse.quote(part, safe="") for part in normalized.split("/"))


def encode_id(value: str) -> str:
    # Drive and site IDs contain commas and punctuation that Graph accepts in the path.
    return urllib.parse.quote(value, safe=",-_.!~*'()")


def drive_item_endpoint(drive_id: str, path: str | None, suffix: str | None = None) -> str:
    encoded_drive_id = encode_id(drive_id)
    encoded_path = encode_path_segments(path or "")
    if encoded_path:
        base = f"/drives/{encoded_drive_id}/root:/{encoded_path}:"
    else:
        base = f"/drives/{encoded_drive_id}/root"
    if suffix:
        return f"{base}/{suffix.lstrip('/')}"
    return base


def with_query(endpoint: str, params: dict[str, Any]) -> str:
    clean = {k: v for k, v in params.items() if v is not None and v != ""}
    if not clean:
        return endpoint
    separator = "&" if "?" in endpoint else "?"
    return endpoint + separator + urllib.parse.urlencode(clean)


def slim_drive_item(item: dict[str, Any]) -> dict[str, Any]:
    slim: dict[str, Any] = {
        "id": item.get("id"),
        "name": item.get("name"),
        "webUrl": item.get("webUrl"),
        "size": item.get("size"),
        "lastModifiedDateTime": item.get("lastModifiedDateTime"),
    }
    if "folder" in item:
        slim["type"] = "folder"
        slim["childCount"] = item.get("folder", {}).get("childCount")
    elif "file" in item:
        slim["type"] = "file"
        slim["mimeType"] = item.get("file", {}).get("mimeType")
    else:
        slim["type"] = "item"
    parent = item.get("parentReference") or {}
    if parent.get("path"):
        slim["parentPath"] = parent.get("path")
    return {k: v for k, v in slim.items() if v is not None}


def resolve_site_id(host: str | None = None, site_path: str | None = None) -> str:
    site = _resolve_personal_site(host=host, site_path=site_path)
    site_id = site.get("id")
    if not site_id:
        raise UserFacingError("Graph did not return a site id.")
    return site_id


def get_default_drive_id(drive_name: str | None = None) -> str:
    configured = env("AZGRAPH_DEFAULT_DRIVE_ID")
    if configured:
        return configured
    drives = _list_site_drives(drive_name=drive_name or default_library())
    if not drives.get("drives"):
        raise UserFacingError(
            "No drive/document library found. Try list_site_drives() and set AZGRAPH_DEFAULT_DRIVE_ID."
        )
    return drives["drives"][0]["id"]


def _resolve_personal_site(host: str | None = None, site_path: str | None = None) -> dict[str, Any]:
    host = host or site_host_default()
    site_path = site_path or personal_site_path_default()
    if not host or not site_path:
        raise UserFacingError(
            "Missing SharePoint site configuration. Pass host/site_path explicitly or set "
            "AZGRAPH_SITE_HOST and AZGRAPH_PERSONAL_SITE_PATH."
        )
    if not site_path.startswith("/"):
        site_path = "/" + site_path
    endpoint = f"/sites/{host}:{site_path}"
    site = graph_get_json(endpoint)
    return {
        "id": site.get("id"),
        "name": site.get("name"),
        "displayName": site.get("displayName"),
        "webUrl": site.get("webUrl"),
        "siteCollection": site.get("siteCollection"),
        "raw": site,
    }


def _list_site_drives(
    site_id: str | None = None,
    host: str | None = None,
    site_path: str | None = None,
    drive_name: str | None = None,
    fetch_all: bool = True,
) -> dict[str, Any]:
    site_id = site_id or resolve_site_id(host=host, site_path=site_path)
    endpoint = f"/sites/{encode_id(site_id)}/drives"
    endpoint = with_query(endpoint, {"$select": "id,name,driveType,webUrl,owner,quota", "$top": 200})
    data = graph_get_json(endpoint, fetch_all=fetch_all)
    drives = data.get("value", [])
    if drive_name:
        drives = [d for d in drives if d.get("name", "").lower() == drive_name.lower()]
    return {
        "site_id": site_id,
        "drives": [
            {
                "id": d.get("id"),
                "name": d.get("name"),
                "driveType": d.get("driveType"),
                "webUrl": d.get("webUrl"),
            }
            for d in drives
        ],
        "count": len(drives),
    }


@mcp.tool()
def verify_az_login() -> dict[str, Any]:
    """Check configured Graph auth provider without returning any token material."""
    provider = env("AZGRAPH_AUTH_PROVIDER", "az").lower()
    account: dict[str, Any] | None = None
    oauth_cache: dict[str, Any] | None = None

    if provider == "az":
        try:
            account_raw = run_az(["account", "show", "--only-show-errors", "-o", "json"])
            account = json.loads(account_raw) if account_raw.strip() else {}
        except Exception as exc:
            raise UserFacingError(
                f"Azure CLI is not logged in or cannot read account state. Run: {az_login_hint()}. Details: {sanitize(str(exc))}"
            ) from exc
    elif provider in {"onedrive", "oauth", "abraunegg"}:
        cache = onedrive_oauth.load_cache()
        oauth_cache = {
            "cache_path": str(onedrive_oauth.default_cache_path()),
            "exists": bool(cache),
            "client_id": cache.get("client_id"),
            "tenant_id": cache.get("tenant_id"),
            "scope_requested": cache.get("scope_requested"),
            "expires_at": cache.get("expires_at"),
            "has_refresh_token": bool(cache.get("refresh_token")),
        }
    else:
        raise UserFacingError("Unknown AZGRAPH_AUTH_PROVIDER. Use 'az' or 'onedrive'.")

    token = get_access_token()
    result: dict[str, Any] = {
        "auth_provider": provider,
        "graph_token_available": bool(token),
    }
    try:
        me = graph_get_json("/me")
        result["graph_user"] = {
            "id": me.get("id"),
            "displayName": me.get("displayName"),
            "mail": me.get("mail"),
            "userPrincipalName": me.get("userPrincipalName"),
        }
    except UserFacingError as exc:
        # Some app grants (including the approved OneDrive Client for Linux app)
        # can access files/sites but not /me because User.Read is not present.
        result["graph_user_error"] = sanitize(str(exc))
        result["configured_site"] = _resolve_personal_site()
    if account is not None:
        result["az_account"] = {
            "name": account.get("name"),
            "tenantId": account.get("tenantId"),
            "user": account.get("user"),
        }
    if oauth_cache is not None:
        result["oauth_cache"] = oauth_cache
    return result


@mcp.tool()
def graph_get(endpoint: str, fetch_all: bool = False, max_pages: int = 5) -> dict[str, Any]:
    """Run a raw Microsoft Graph GET against /v1.0. Example: /me or /sites/{id}/drives."""
    if not endpoint.strip().startswith(("/", "https://graph.microsoft.com/")):
        raise UserFacingError("endpoint must start with '/' or 'https://graph.microsoft.com/'.")
    return graph_get_json(endpoint, fetch_all=fetch_all, max_pages=max_pages)


@mcp.tool()
def resolve_personal_site(host: str | None = None, site_path: str | None = None) -> dict[str, Any]:
    """Resolve a OneDrive Business personal SharePoint site to its Graph site id."""
    return _resolve_personal_site(host=host, site_path=site_path)


@mcp.tool()
def list_site_drives(
    site_id: str | None = None,
    host: str | None = None,
    site_path: str | None = None,
    drive_name: str | None = None,
) -> dict[str, Any]:
    """List document libraries/drives for a SharePoint site or the configured personal site."""
    return _list_site_drives(site_id=site_id, host=host, site_path=site_path, drive_name=drive_name)


@mcp.tool()
def list_onedrive_path(
    path: str = "/",
    drive_id: str | None = None,
    drive_name: str | None = None,
    top: int = 200,
    fetch_all: bool = False,
) -> dict[str, Any]:
    """List children under a OneDrive/SharePoint drive path without syncing the folder locally."""
    drive_id = drive_id or get_default_drive_id(drive_name=drive_name)
    endpoint = drive_item_endpoint(drive_id, path, suffix="children")
    endpoint = with_query(
        endpoint,
        {
            "$select": "id,name,size,webUrl,file,folder,lastModifiedDateTime,parentReference",
            "$top": min(max(int(top), 1), 999),
        },
    )
    data = graph_get_json(endpoint, fetch_all=fetch_all)
    items = [slim_drive_item(item) for item in data.get("value", [])]
    return {
        "drive_id": drive_id,
        "path": normalize_drive_path(path) or "/",
        "items": items,
        "count": len(items),
        "nextLink": data.get("@odata.nextLink"),
        "pagesFetched": data.get("_pagesFetched"),
        "truncatedNextLink": data.get("_truncatedNextLink"),
    }


@mcp.tool()
def get_onedrive_item(path: str, drive_id: str | None = None, drive_name: str | None = None) -> dict[str, Any]:
    """Get metadata for a OneDrive/SharePoint drive item by path."""
    drive_id = drive_id or get_default_drive_id(drive_name=drive_name)
    endpoint = drive_item_endpoint(drive_id, path)
    endpoint = with_query(endpoint, {"$select": "id,name,size,webUrl,file,folder,lastModifiedDateTime,parentReference"})
    item = graph_get_json(endpoint)
    return {"drive_id": drive_id, "path": normalize_drive_path(path) or "/", "item": slim_drive_item(item), "raw": item}


@mcp.tool()
def search_onedrive(query: str, drive_id: str | None = None, drive_name: str | None = None, top: int = 50) -> dict[str, Any]:
    """Search within the default or specified OneDrive/SharePoint drive."""
    if not query.strip():
        raise UserFacingError("query must not be empty")
    drive_id = drive_id or get_default_drive_id(drive_name=drive_name)
    q = urllib.parse.quote(query, safe="")
    endpoint = f"/drives/{encode_id(drive_id)}/root/search(q='{q}')"
    endpoint = with_query(
        endpoint,
        {
            "$select": "id,name,size,webUrl,file,folder,lastModifiedDateTime,parentReference",
            "$top": min(max(int(top), 1), 200),
        },
    )
    data = graph_get_json(endpoint)
    items = [slim_drive_item(item) for item in data.get("value", [])]
    return {"drive_id": drive_id, "query": query, "items": items, "count": len(items)}


@mcp.tool()
def read_onedrive_text_file(
    path: str,
    drive_id: str | None = None,
    drive_name: str | None = None,
    max_bytes: int = 200_000,
    encoding: str = "utf-8",
) -> dict[str, Any]:
    """Download a remote file into memory and return decoded text, capped by max_bytes."""
    drive_id = drive_id or get_default_drive_id(drive_name=drive_name)
    endpoint = drive_item_endpoint(drive_id, path, suffix="content")
    data, content_type, status, headers = graph_request("GET", endpoint, extra_headers={"Accept": "*/*"})
    truncated = len(data) > max_bytes
    text = data[:max_bytes].decode(encoding, "replace")
    return {
        "drive_id": drive_id,
        "path": normalize_drive_path(path),
        "contentType": content_type or headers.get("Content-Type"),
        "bytes": len(data),
        "truncated": truncated,
        "text": text,
    }


@mcp.tool()
def download_onedrive_file(
    path: str,
    output_path: str | None = None,
    drive_id: str | None = None,
    drive_name: str | None = None,
) -> dict[str, Any]:
    """Download one remote OneDrive file to local disk on demand."""
    drive_id = drive_id or get_default_drive_id(drive_name=drive_name)
    normalized = normalize_drive_path(path)
    if not normalized:
        raise UserFacingError("path must name a file, not the drive root")
    endpoint = drive_item_endpoint(drive_id, normalized, suffix="content")
    data, content_type, _status, headers = graph_request("GET", endpoint, extra_headers={"Accept": "*/*"})

    if output_path:
        dest = Path(output_path).expanduser()
    else:
        download_dir = Path(env("AZGRAPH_DOWNLOAD_DIR", str(Path.cwd() / "onedrive-downloads"))).expanduser()
        filename = Path(normalized).name or "downloaded-file"
        dest = download_dir / filename
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return {
        "drive_id": drive_id,
        "path": normalized,
        "output_path": str(dest.resolve()),
        "bytes": len(data),
        "contentType": content_type or headers.get("Content-Type") or mimetypes.guess_type(str(dest))[0],
    }


def main() -> None:
    try:
        mcp.run(transport="stdio")
    except UserFacingError as exc:
        print(sanitize(str(exc)), file=sys.stderr)
        raise SystemExit(2) from exc


if __name__ == "__main__":
    main()
