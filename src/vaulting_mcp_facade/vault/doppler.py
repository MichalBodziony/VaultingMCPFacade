"""Doppler vault provider implementation.

Authentication
--------------
Doppler uses service token-based authentication. The service token is passed
as a Bearer token in the Authorization header.

Secret retrieval
----------------
Endpoint: GET /v3/configs/config/secrets/{name}

The response JSON contains a `computed` field with the actual secret value.
For secrets with multiple values, the `secret_path` can be used to navigate
the JSON structure.

Examples
--------
* ``secret_id = "DATABASE_PASSWORD"`` → retrieves the DATABASE_PASSWORD secret
* ``secret_path = "computed"`` → extracts the computed value from the response
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from vaulting_mcp_facade.config import DopplerConfig
from vaulting_mcp_facade.vault.base import SecretValue, VaultProvider, VaultProviderError

logger = logging.getLogger(__name__)

_PROVIDER_NAME = "doppler"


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


class DopplerVaultProvider(VaultProvider):
    """Vault provider backed by Doppler.

    Parameters
    ----------
    config:
        Validated :class:`~vaulting_mcp_facade.config.DopplerConfig`.
    """

    def __init__(self, config: DopplerConfig) -> None:
        self._config = config
        # Shared async HTTP client – created lazily on first use
        self._http: httpx.AsyncClient | None = None

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _get_http_client(self) -> httpx.AsyncClient:
        if self._http is None or self._http.is_closed:
            self._http = httpx.AsyncClient(timeout=30.0)
        return self._http

    # ------------------------------------------------------------------
    # VaultProvider interface
    # ------------------------------------------------------------------

    async def get_secret(self, secret_id: str, secret_path: str) -> SecretValue:
        """Retrieve a secret from Doppler.

        Parameters
        ----------
        secret_id:
            Name of the secret in Doppler (e.g., "DATABASE_PASSWORD").
        secret_path:
            Dot-separated path to the field inside the secret JSON response
            that holds the actual secret value. Typically "computed" for the
            computed value, or "raw" for the raw value.
        """
        url = f"{self._config.api_url.rstrip('/')}/v3/configs/config/secrets/{secret_id}"
        logger.debug("Fetching secret name=%s from Doppler (project=%s, config=%s)", 
                     secret_id, self._config.project, self._config.config)

        client = self._get_http_client()
        try:
            response = await client.get(
                url,
                headers={
                    "Authorization": f"Bearer {self._config.service_token}",
                    "Accept": "application/json",
                },
                params={
                    "project": self._config.project,
                    "config": self._config.config,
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
            logger.debug("Doppler HTTP client closed")

# Made with Bob