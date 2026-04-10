"""OAuth 2.0 Authorization Code flow for Zoom API with encrypted token storage."""

import json
import os
import secrets
import time
from pathlib import Path
from typing import Optional

import httpx
from cryptography.fernet import Fernet

ZOOM_AUTHORIZE_URL = "https://zoom.us/oauth/authorize"
ZOOM_TOKEN_URL = "https://zoom.us/oauth/token"


class TokenStorage:
    """Persist OAuth tokens to disk using symmetric encryption (Fernet / AES-128-CBC)."""

    def __init__(self, storage_path: str, encryption_key: Optional[str] = None):
        self.path = Path(storage_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

        if encryption_key:
            self._fernet = Fernet(encryption_key.encode())
        else:
            key_path = self.path.parent / ".token_key"
            if key_path.exists():
                self._fernet = Fernet(key_path.read_bytes().strip())
            else:
                key = Fernet.generate_key()
                key_path.write_bytes(key)
                key_path.chmod(0o600)
                self._fernet = Fernet(key)

    def save(self, token_data: dict) -> None:
        encrypted = self._fernet.encrypt(json.dumps(token_data).encode())
        self.path.write_bytes(encrypted)
        self.path.chmod(0o600)

    def load(self) -> Optional[dict]:
        if not self.path.exists():
            return None
        try:
            decrypted = self._fernet.decrypt(self.path.read_bytes())
            return json.loads(decrypted)
        except Exception:
            return None

    def clear(self) -> None:
        if self.path.exists():
            self.path.unlink()


class OAuthManager:
    """Manages Zoom OAuth 2.0 Authorization Code flow and token lifecycle."""

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        redirect_uri: str,
        storage: TokenStorage,
    ):
        self.client_id = client_id
        self.client_secret = client_secret
        self.redirect_uri = redirect_uri
        self.storage = storage
        self._pending_states: dict[str, float] = {}  # state -> issued_at timestamp

    def get_authorization_url(self) -> tuple[str, str]:
        """Build the Zoom authorization URL. Returns (url, state)."""
        state = secrets.token_urlsafe(32)
        self._pending_states[state] = time.time()
        # Prune stale states (older than 10 minutes)
        cutoff = time.time() - 600
        self._pending_states = {s: t for s, t in self._pending_states.items() if t > cutoff}

        url = (
            f"{ZOOM_AUTHORIZE_URL}"
            f"?response_type=code"
            f"&client_id={self.client_id}"
            f"&redirect_uri={self.redirect_uri}"
            f"&state={state}"
        )
        return url, state

    def verify_state(self, state: str) -> bool:
        """Validate the OAuth state parameter to prevent CSRF."""
        issued_at = self._pending_states.pop(state, None)
        if issued_at is None:
            return False
        return (time.time() - issued_at) < 600

    async def exchange_code(self, code: str) -> dict:
        """Exchange an authorization code for access + refresh tokens."""
        async with httpx.AsyncClient() as client:
            resp = await client.post(
                ZOOM_TOKEN_URL,
                auth=(self.client_id, self.client_secret),
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": self.redirect_uri,
                },
            )
            resp.raise_for_status()
            token_data = resp.json()
            token_data["expires_at"] = time.time() + token_data.get("expires_in", 3600)
            self.storage.save(token_data)
            return token_data

    async def get_valid_token(self) -> Optional[str]:
        """Return a valid access token, refreshing automatically if expired."""
        token_data = self.storage.load()
        if not token_data:
            return None

        # Refresh proactively if expiring within 60 seconds
        if time.time() >= token_data.get("expires_at", 0) - 60:
            refresh_token = token_data.get("refresh_token")
            if not refresh_token:
                return None
            try:
                token_data = await self._refresh(refresh_token)
            except Exception:
                return None

        return token_data.get("access_token")

    async def _refresh(self, refresh_token: str) -> dict:
        async with httpx.AsyncClient() as client:
            resp = await client.post(
                ZOOM_TOKEN_URL,
                auth=(self.client_id, self.client_secret),
                data={"grant_type": "refresh_token", "refresh_token": refresh_token},
            )
            resp.raise_for_status()
            token_data = resp.json()
            token_data["expires_at"] = time.time() + token_data.get("expires_in", 3600)
            self.storage.save(token_data)
            return token_data

    def is_authenticated(self) -> bool:
        return self.storage.load() is not None


def create_oauth_manager() -> OAuthManager:
    """Build an OAuthManager from environment variables."""
    from dotenv import load_dotenv
    load_dotenv()

    client_id = os.environ["ZOOM_CLIENT_ID"]
    client_secret = os.environ["ZOOM_CLIENT_SECRET"]
    redirect_uri = os.environ.get("ZOOM_REDIRECT_URI", "http://localhost:8090/callback")
    storage_path = os.environ.get("TOKEN_STORAGE_PATH", ".tokens/zoom_token.enc")
    encryption_key = os.environ.get("TOKEN_ENCRYPTION_KEY")

    storage = TokenStorage(storage_path, encryption_key)
    return OAuthManager(client_id, client_secret, redirect_uri, storage)
