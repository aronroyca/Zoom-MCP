"""Async Zoom API client with automatic token refresh and error handling."""

from typing import Optional

import httpx

ZOOM_API_BASE = "https://api.zoom.us/v2"


class ZoomAPIError(Exception):
    """Raised when the Zoom API returns an error."""

    def __init__(self, status_code: int, message: str):
        self.status_code = status_code
        super().__init__(message)


class NotAuthenticatedError(ZoomAPIError):
    """Raised when no valid OAuth token is available."""

    def __init__(self):
        super().__init__(
            401,
            "Not authenticated with Zoom. Run `zoom-mcp-auth` to complete the OAuth flow.",
        )


class ZoomClient:
    """Thin async wrapper around the Zoom REST API.

    Handles auth headers and error normalization. Token refresh is delegated
    to the OAuthManager passed in at construction time.
    """

    def __init__(self, oauth_manager) -> None:
        self._oauth = oauth_manager
        self._http: Optional[httpx.AsyncClient] = None

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def _client(self) -> httpx.AsyncClient:
        if self._http is None or self._http.is_closed:
            self._http = httpx.AsyncClient(
                base_url=ZOOM_API_BASE,
                timeout=httpx.Timeout(30.0, connect=10.0),
                follow_redirects=True,
            )
        return self._http

    async def close(self) -> None:
        if self._http and not self._http.is_closed:
            await self._http.aclose()

    # ------------------------------------------------------------------
    # Request helpers
    # ------------------------------------------------------------------

    async def _auth_headers(self) -> dict[str, str]:
        token = await self._oauth.get_valid_token()
        if not token:
            raise NotAuthenticatedError()
        return {"Authorization": f"Bearer {token}"}

    async def get(self, path: str, params: Optional[dict] = None) -> dict:
        """GET a Zoom API endpoint. Returns parsed JSON."""
        client = await self._client()
        headers = await self._auth_headers()
        resp = await client.get(path, headers=headers, params=_clean_params(params))
        _raise_for_status(resp, path)
        return resp.json()

    async def get_paginated(
        self,
        path: str,
        result_key: str,
        params: Optional[dict] = None,
        max_items: int = 300,
    ) -> list:
        """Fetch all pages from a paginated Zoom endpoint.

        Zoom uses `next_page_token` for pagination on most list endpoints.
        """
        collected: list = []
        page_params = dict(params or {})
        page_params.setdefault("page_size", 300)

        while True:
            data = await self.get(path, params=page_params)
            items = data.get(result_key, [])
            collected.extend(items)

            next_token = data.get("next_page_token")
            if not next_token or len(collected) >= max_items:
                break
            page_params["next_page_token"] = next_token

        return collected[:max_items]

    async def download_text(self, url: str) -> str:
        """Download a file URL (e.g. a VTT transcript) with the current bearer token."""
        token = await self._oauth.get_valid_token()
        if not token:
            raise NotAuthenticatedError()
        client = await self._client()
        # Zoom requires token either as query param or header for file downloads
        resp = await client.get(
            url,
            headers={"Authorization": f"Bearer {token}"},
            follow_redirects=True,
        )
        if not resp.is_success:
            raise ZoomAPIError(resp.status_code, f"Failed to download file: HTTP {resp.status_code}")
        return resp.text


# ------------------------------------------------------------------
# Internal helpers
# ------------------------------------------------------------------

def _clean_params(params: Optional[dict]) -> Optional[dict]:
    """Remove None values so they don't appear as 'None' strings in the query."""
    if params is None:
        return None
    return {k: v for k, v in params.items() if v is not None}


def _raise_for_status(resp: httpx.Response, path: str) -> None:
    if resp.is_success:
        return
    if resp.status_code == 401:
        raise ZoomAPIError(401, "Zoom token expired or invalid. Re-run `zoom-mcp-auth`.")
    if resp.status_code == 403:
        raise ZoomAPIError(403, f"Permission denied for {path}. Check your Zoom app scopes.")
    if resp.status_code == 404:
        raise ZoomAPIError(404, f"Resource not found: {path}")
    if resp.status_code == 429:
        raise ZoomAPIError(429, "Zoom API rate limit reached. Wait a moment and retry.")
    body = resp.text[:300]
    raise ZoomAPIError(resp.status_code, f"Zoom API error on {path}: {body}")
