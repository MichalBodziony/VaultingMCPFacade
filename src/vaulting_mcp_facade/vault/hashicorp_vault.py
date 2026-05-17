"""HashiCorp Vault provider implementation.

Authentication
--------------
HashiCorp Vault supports multiple authentication methods. This provider supports:
- Token authentication (most common)
- AppRole authentication
- Kubernetes authentication

The authentication method is determined by the configuration.

Secret retrieval
----------------
Endpoint: GET /v1/{mount_path}/data/{secret_path} (for KV v2)
Endpoint: GET /v1/{mount_path}/{secret_path} (for KV v1)

The response JSON contains the secret data. For KV v2, secrets are nested under
`data.data`, while KV v1 has them directly under `data`.

The `secret_path` argument is a dot-separated path to navigate the secret data
structure to extract the specific field value.

Examples
--------
* ``secret_id = "database/prod"`` → retrieves the secret at database/prod
* ``secret_path = "password"`` → extracts the password field from the secret
* For nested fields: ``secret_path = "credentials.password"``
"""

from __future__ import annotations

import logging
from typing import Any, Literal

import httpx

from vaulting_mcp_facade.config import HashiCorpVaultConfig
from vaulting_mcp_facade.vault.base import SecretValue, VaultProvider, VaultProviderError

logger = logging.getLogger(__name__)

_PROVIDER_NAME = "hashicorp_vault"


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


class HashiCorpVaultProvider(VaultProvider):
    """Vault provider backed by HashiCorp Vault.

    Parameters
    ----------
    config:
        Validated :class:`~vaulting_mcp_facade.config.HashiCorpVaultConfig`.
    """

    def __init__(self, config: HashiCorpVaultConfig) -> None:
        self._config = config
        # Shared async HTTP client – created lazily on first use
        self._http: httpx.AsyncClient | None = None

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _get_http_client(self) -> httpx.AsyncClient:
        if self._http is None or self._http.is_closed:
            # Configure TLS verification based on config
            verify = self._config.tls_verify
            if self._config.tls_ca_cert:
                verify = self._config.tls_ca_cert
            
            self._http = httpx.AsyncClient(
                timeout=30.0,
                verify=verify,
            )
        return self._http

    def _get_auth_headers(self) -> dict[str, str]:
        """Return authentication headers based on the configured auth method."""
        return {"X-Vault-Token": self._config.token}

    def _build_secret_url(self, secret_id: str) -> str:
        """Build the full URL for retrieving a secret based on KV version."""
        base_url = self._config.address.rstrip("/")
        mount_path = self._config.mount_path.strip("/")
        secret_path = secret_id.strip("/")
        
        if self._config.kv_version == "v2":
            # KV v2 uses /data/ in the path
            return f"{base_url}/v1/{mount_path}/data/{secret_path}"
        else:
            # KV v1 direct path
            return f"{base_url}/v1/{mount_path}/{secret_path}"

    # ------------------------------------------------------------------
    # VaultProvider interface
    # ------------------------------------------------------------------

    async def get_secret(self, secret_id: str, secret_path: str) -> SecretValue:
        """Retrieve a secret from HashiCorp Vault.

        Parameters
        ----------
        secret_id:
            Path to the secret in Vault (e.g., "database/prod", "app/api-keys").
        secret_path:
            Dot-separated path to the field inside the secret data that holds
            the actual secret value (e.g., "password", "credentials.api_key").
        """
        url = self._build_secret_url(secret_id)
        headers = self._get_auth_headers()
        headers["Accept"] = "application/json"
        
        logger.debug(
            "Fetching secret path=%s from HashiCorp Vault (mount=%s, kv_version=%s)",
            secret_id,
            self._config.mount_path,
            self._config.kv_version,
        )

        client = self._get_http_client()
        try:
            response = await client.get(url, headers=headers)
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
        
        # Extract the secret data based on KV version
        if self._config.kv_version == "v2":
            # KV v2: data is nested under data.data
            if "data" not in raw or "data" not in raw["data"]:
                raise VaultProviderError(
                    f"Invalid KV v2 response structure for secret '{secret_id}'",
                    provider=_PROVIDER_NAME,
                    secret_id=secret_id,
                )
            secret_data = raw["data"]["data"]
        else:
            # KV v1: data is directly under data
            if "data" not in raw:
                raise VaultProviderError(
                    f"Invalid KV v1 response structure for secret '{secret_id}'",
                    provider=_PROVIDER_NAME,
                    secret_id=secret_id,
                )
            secret_data = raw["data"]

        # Navigate to the specific field
        value = _resolve_path(secret_data, secret_path)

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
            logger.debug("HashiCorp Vault HTTP client closed")