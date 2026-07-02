from __future__ import annotations

import json
import os
import secrets
import stat
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

ABRAUNEGG_CLIENT_ID = "d50ca740-c83f-4d1b-b616-12c519384f0c"
DEFAULT_TENANT = "organizations"
READONLY_SCOPES = "Files.Read Files.Read.All Sites.Read.All offline_access"
READWRITE_SCOPES = "Files.ReadWrite Files.ReadWrite.All Sites.ReadWrite.All offline_access"


class OAuthError(RuntimeError):
    pass


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def tenant_id() -> str:
    return env("AZGRAPH_TENANT_ID", DEFAULT_TENANT)


def client_id() -> str:
    return env("AZGRAPH_ONEDRIVE_CLIENT_ID", ABRAUNEGG_CLIENT_ID)


def scopes() -> str:
    configured = env("AZGRAPH_ONEDRIVE_SCOPES")
    if configured:
        return configured
    if env("AZGRAPH_ONEDRIVE_READWRITE", "false").lower() in {"1", "true", "yes"}:
        return READWRITE_SCOPES
    return READONLY_SCOPES


def token_url(tenant: str | None = None) -> str:
    tenant = tenant or tenant_id()
    return f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"


def authorize_url(redirect_uri: str, tenant: str | None = None, state: str | None = None) -> str:
    tenant = tenant or tenant_id()
    params = {
        "client_id": client_id(),
        "scope": scopes(),
        "response_type": "code",
        "prompt": "login",
        "redirect_uri": redirect_uri,
    }
    if state:
        params["state"] = state
    return f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/authorize?" + urllib.parse.urlencode(params)


def default_cache_path() -> Path:
    default = Path(os.environ.get("XDG_CONFIG_HOME", "~/.config")) / "azure-graph-onedrive-mcp" / "onedrive-oauth-token.json"
    return Path(env("AZGRAPH_ONEDRIVE_TOKEN_CACHE", str(default))).expanduser()


def load_cache(path: Path | None = None) -> dict[str, Any]:
    path = path or default_cache_path()
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def save_cache(data: dict[str, Any], path: Path | None = None) -> None:
    path = path or default_cache_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, sort_keys=True)
    os.chmod(tmp, stat.S_IRUSR | stat.S_IWUSR)
    tmp.replace(path)


def token_post(form: dict[str, str]) -> dict[str, Any]:
    body = urllib.parse.urlencode(form).encode("utf-8")
    req = urllib.request.Request(
        token_url(),
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        payload = exc.read().decode("utf-8", "replace")
        raise OAuthError(f"OAuth token endpoint HTTP {exc.code}: {payload}") from exc


def cache_token_response(response: dict[str, Any], redirect_uri: str | None = None) -> dict[str, Any]:
    now = int(time.time())
    existing = load_cache()
    merged = dict(existing)
    merged.update(response)
    if redirect_uri:
        merged["redirect_uri"] = redirect_uri
    if "expires_in" in response:
        merged["expires_at"] = now + int(response.get("expires_in", 0)) - 120
    merged["client_id"] = client_id()
    merged["tenant_id"] = tenant_id()
    merged["scope_requested"] = scopes()
    save_cache(merged)
    return merged


def exchange_code(code: str, redirect_uri: str) -> dict[str, Any]:
    response = token_post(
        {
            "client_id": client_id(),
            "redirect_uri": redirect_uri,
            "code": code,
            "grant_type": "authorization_code",
        }
    )
    return cache_token_response(response, redirect_uri=redirect_uri)


def refresh_token(cache: dict[str, Any] | None = None) -> dict[str, Any]:
    cache = cache or load_cache()
    refresh = cache.get("refresh_token")
    if not refresh:
        raise OAuthError("No refresh_token in OneDrive OAuth cache. Run scripts/login_onedrive_oauth.py first.")
    redirect_uri = cache.get("redirect_uri") or "https://login.microsoftonline.com/common/oauth2/nativeclient"
    response = token_post(
        {
            "client_id": client_id(),
            "redirect_uri": redirect_uri,
            "refresh_token": refresh,
            "grant_type": "refresh_token",
        }
    )
    return cache_token_response(response, redirect_uri=redirect_uri)


def get_access_token() -> str:
    cache = load_cache()
    token = cache.get("access_token")
    expires_at = int(cache.get("expires_at") or 0)
    if token and expires_at > int(time.time()):
        return token
    refreshed = refresh_token(cache)
    token = refreshed.get("access_token")
    if not token:
        raise OAuthError("OAuth refresh did not return an access_token.")
    return token
