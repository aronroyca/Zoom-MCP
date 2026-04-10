"""One-time OAuth setup CLI.

Run once before starting the MCP server:
    zoom-mcp-auth
    python -m zoom_mcp.auth_cli

Opens the Zoom authorization page in your browser, listens for the OAuth
callback on localhost, exchanges the code for tokens, and saves them
encrypted to disk.
"""

import asyncio
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

from zoom_mcp.auth import create_oauth_manager

_received_code: str | None = None
_received_state: str | None = None
_received_error: str | None = None


class _CallbackHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        global _received_code, _received_state, _received_error
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)

        _received_error = params.get("error", [None])[0]
        _received_code = params.get("code", [None])[0]
        _received_state = params.get("state", [None])[0]

        if _received_code:
            body = b"<h2>Authorization successful!</h2><p>You can close this window.</p>"
            status = 200
        else:
            body = f"<h2>Authorization failed</h2><p>{_received_error}</p>".encode()
            status = 400

        self.send_response(status)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args) -> None:  # noqa: ANN002
        pass  # Suppress access log noise


def main() -> None:
    oauth = create_oauth_manager()

    if oauth.is_authenticated():
        print("Already authenticated. Token found on disk.")
        print("Run `zoom-mcp` to start the server.")
        return

    auth_url, expected_state = oauth.get_authorization_url()

    # Parse redirect URI to get the callback port
    from urllib.parse import urlparse as _up
    parsed_redirect = _up(oauth.redirect_uri)
    port = parsed_redirect.port or 8090
    host = parsed_redirect.hostname or "localhost"

    print(f"\nOpening Zoom authorization in your browser...")
    print(f"  {auth_url}\n")
    print(f"Waiting for OAuth callback on {host}:{port} ...")
    webbrowser.open(auth_url)

    server = HTTPServer((host, port), _CallbackHandler)
    server.handle_request()  # blocks until one request is received

    if _received_error:
        print(f"\nAuthorization failed: {_received_error}", file=sys.stderr)
        sys.exit(1)

    if not _received_code:
        print("\nNo authorization code received.", file=sys.stderr)
        sys.exit(1)

    if _received_state != expected_state:
        print("\nState mismatch — possible CSRF attack. Aborting.", file=sys.stderr)
        sys.exit(1)

    print("Code received. Exchanging for tokens...")
    asyncio.run(oauth.exchange_code(_received_code))

    print("\nAuthentication successful! Tokens saved.")
    print("Run `zoom-mcp` to start the MCP server.")


if __name__ == "__main__":
    main()
