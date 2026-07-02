from __future__ import annotations

import argparse
import http.server
import secrets
import socket
import socketserver
import sys
import time
import urllib.parse
import webbrowser
from dataclasses import dataclass

from . import oauth


@dataclass
class CallbackResult:
    code: str | None = None
    error: str | None = None
    state: str | None = None


def find_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def make_handler(result: CallbackResult, expected_state: str):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args):
            return

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            result.code = qs.get("code", [None])[0]
            result.error = qs.get("error_description", qs.get("error", [None]))[0]
            result.state = qs.get("state", [None])[0]
            if result.state != expected_state:
                result.error = "OAuth state mismatch"
                result.code = None
            body = b"<html><body><h1>OneDrive OAuth received</h1><p>You can close this tab and return to Hermes.</p></body></html>"
            self.send_response(200 if result.code else 400)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    return Handler


def main() -> int:
    parser = argparse.ArgumentParser(description="Authenticate the azure-graph-onedrive MCP using the approved OneDrive Client for Linux app.")
    parser.add_argument("--port", type=int, default=0, help="Local callback port. Default: auto-select.")
    parser.add_argument("--no-open-browser", action="store_true", help="Print URL only; do not call webbrowser.open.")
    parser.add_argument("--timeout", type=int, default=600, help="Seconds to wait for browser callback.")
    args = parser.parse_args()

    port = args.port or find_port()
    redirect_uri = f"http://localhost:{port}/"
    state = secrets.token_urlsafe(16)
    url = oauth.authorize_url(redirect_uri=redirect_uri, state=state)
    result = CallbackResult()

    class ReuseServer(socketserver.TCPServer):
        allow_reuse_address = True

    with ReuseServer(("127.0.0.1", port), make_handler(result, state)) as server:
        print(f"CALLBACK_PORT={port}", flush=True)
        print(f"REDIRECT_URI={redirect_uri}", flush=True)
        print("AUTH_URL=" + url, flush=True)
        if not args.no_open_browser:
            webbrowser.open(url)
        deadline = time.time() + args.timeout
        while time.time() < deadline and not result.code and not result.error:
            server.handle_request()
        if not result.code:
            print(f"ERROR: {result.error or 'timed out waiting for OAuth callback'}", file=sys.stderr)
            return 1
        try:
            cached = oauth.exchange_code(result.code, redirect_uri)
        except Exception as exc:
            print(f"ERROR: token exchange failed: {exc}", file=sys.stderr)
            return 1
        print("LOGIN_OK=1", flush=True)
        print("TOKEN_CACHE=" + str(oauth.default_cache_path()), flush=True)
        print("EXPIRES_AT=" + str(cached.get("expires_at", "")), flush=True)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
