"""IBM Cloud Secrets Manager vault provider implementation.

Authentication flow
-------------------
IBM Cloud Secrets Manager uses IAM token-based authentication.  This provider
exchanges the API key (read from an environment variable) for a short-lived
Bearer token via the IAM token endpoint, then uses that token to call the
Secrets Manager REST API.

Secret retrieval
----------------
Endpoint: GET /api/v2/secrets/{id}

The response JSON contains a ``payload`` field for *arbitrary_secret* type
secrets, and a ``credentials`` object for *username_password* type secrets.
The ``secret_path`` argument is a dot-separated JSON field path that is
evaluated against the response body to extract the actual value.

Examples
--------
* ``secret_path = "payload"``          → ``response["payload"]``
* ``secret_path = "credentials.password"`` → ``response["credentials"]["password"]``
"""

from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from vaulting_mcp_facade.config import IBMCloudSecretsManagerConfig
from vaulting_mcp_facade.vault.base import SecretValue, VaultProvider, VaultProviderError

logger = logging.getLogger(__name__)

_PROVIDER_NAME = "ibm_cloud_secrets_manager"
# Refresh the IAM token 60 seconds before it actually expires
_TOKEN_REFRESH_BUFFER_SECONDS = 60


def _resolve_path(data: dict[str, Any], path: str) -> str:
    """Walk *data* following the dot-separated *path* and return the leaf value as a string.

    Raises
    ------
    VaultProviderError
        When any segment of the path is missing in *data*.
    """
    parts = path.split(".")
    current: Any = data
    for part in parts:
        if not isinstance(current, dict) or part not in current:
            raise VaultProviderError(
                f"Field path '{path}' not found in secret response (failed at segment '{part}')",
                provider=_PROVIDER_NAME,
            )
        current = current[part]
    if not isinstance(current, str):
        # Coerce non-string leaf values (e.g. numbers) to string
        current = str(current)
    return current


class _IAMTokenCache:
    """Simple in-memory cache for an IAM Bearer token."""

    def __init__(self) -> None:
        self._token: str | None = None
        self._expires_at: float = 0.0

    def is_valid(self) -> bool:
        return self._token is not None and time.monotonic() < self._expires_at

    def set(self, token: str, expires_in: int) -> None:
        self._token = token
        self._expires_at = time.monotonic() + expires_in - _TOKEN_REFRESH_BUFFER_SECONDS

    @property
    def token(self) -> str:
        if self._token is None:
            raise RuntimeError("Token cache is empty – call set() first")
        return self._token


class IBMCloudSecretsManagerProvider(VaultProvider):
    """Vault provider backed by IBM Cloud Secrets Manager.

    Parameters
    ----------
    config:
        Validated :class:`~vaulting_mcp_facade.config.IBMCloudSecretsManagerConfig`.
    """

    def __init__(self, config: IBMCloudSecretsManagerConfig) -> None:
        self._config = config
        self._token_cache = _IAMTokenCache()
        # Shared async HTTP client – created lazily on first use
        self._http: httpx.AsyncClient | None = None

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _get_http_client(self) -> httpx.AsyncClient:
        if self._http is None or self._http.is_closed:
            self._http = httpx.AsyncClient(timeout=30.0)
        return self._http

    async def _get_iam_token(self) -> str:
        """Return a valid IAM Bearer token, refreshing it if necessary."""
        if self._token_cache.is_valid():
            return self._token_cache.token

        logger.debug("Refreshing IBM Cloud IAM token from %s", self._config.iam_token_url)
        client = self._get_http_client()
        try:
            response = await client.post(
                self._config.iam_token_url,
                data={
                    "grant_type": "urn:ibm:params:oauth:grant-type:apikey",
                    "apikey": self._config.api_key,
                },
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise VaultProviderError(
                f"Failed to obtain IAM token: HTTP {exc.response.status_code} – {exc.response.text}",
                provider=_PROVIDER_NAME,
                cause=exc,
            ) from exc
        except httpx.RequestError as exc:
            raise VaultProviderError(
                f"Network error while obtaining IAM token: {exc}",
                provider=_PROVIDER_NAME,
                cause=exc,
            ) from exc

        payload = response.json()
        token: str = payload["access_token"]
        expires_in: int = int(payload.get("expires_in", 3600))
        self._token_cache.set(token, expires_in)
        logger.debug("IAM token refreshed, expires_in=%d s", expires_in)
        return token

    # ------------------------------------------------------------------
    # VaultProvider interface
    # ------------------------------------------------------------------

    async def get_secret(self, secret_id: str, secret_path: str) -> SecretValue:
        """Retrieve a secret from IBM Cloud Secrets Manager.

        Parameters
        ----------
        secret_id:
            UUID of the secret in IBM Cloud Secrets Manager.
        secret_path:
            Dot-separated path to the field inside the secret JSON response
            that holds the actual secret value (e.g. ``"payload"`` or
            ``"credentials.password"``).
        """
        token = await self._get_iam_token()
        url = f"{self._config.endpoint.rstrip('/')}/api/v2/secrets/{secret_id}"
        logger.debug("Fetching secret id=%s from %s", secret_id, url)

        client = self._get_http_client()
        try:
            response = await client.get(
                url,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Accept": "application/json",
                },
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise VaultProviderError(
                f"Failed to retrieve secret: HTTP {exc.response.status_code} – {exc.response.text}",
                provider=_PROVIDER_NAME,
                secret_id=secret_id,
                cause=exc,
            ) from exc
        except httpx.RequestError as exc:
            raise VaultProviderError(
                f"Network error while retrieving secret: {exc}",
                provider=_PROVIDER_NAME,
                secret_id=secret_id,
                cause=exc,
            ) from exc

        raw: dict[str, Any] = response.json()
        value = _resolve_path(raw, secret_path)

        return SecretValue(
            secret_id=secret_id,
            secret_path=secret_path,
            value=value,
            raw=raw,
        )

    async def close(self) -> None:
        """Close the underlying HTTP client."""
        if self._http is not None and not self._http.is_closed:
            await self._http.aclose()
            logger.debug("IBM Cloud Secrets Manager HTTP client closed")

# Made with Bob
