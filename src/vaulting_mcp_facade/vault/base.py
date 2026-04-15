"""Abstract base class for vault providers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class SecretValue:
    """Holds a retrieved secret value along with its metadata."""

    secret_id: str
    secret_path: str
    # The actual secret payload – typically a string (password, token, etc.)
    value: str
    # Raw response payload from the vault provider for advanced use-cases
    raw: dict[str, Any]


class VaultProvider(ABC):
    """Abstract interface that every vault provider must implement.

    A vault provider is responsible for retrieving secret values given a
    *secret_id* and an optional *secret_path* (the meaning of each field is
    provider-specific but the interface is uniform).

    Implementations must be safe to use concurrently (i.e. they should not
    hold mutable shared state without proper synchronisation).
    """

    @abstractmethod
    async def get_secret(self, secret_id: str, secret_path: str) -> SecretValue:
        """Retrieve a secret from the vault.

        Parameters
        ----------
        secret_id:
            Provider-specific identifier for the secret resource.
            For IBM Cloud Secrets Manager this is the secret's UUID.
        secret_path:
            Provider-specific path / field within the secret resource that
            holds the actual value.  For IBM Cloud Secrets Manager this is
            the JSON field path inside the secret payload
            (e.g. ``"payload"`` or ``"credentials.password"``).

        Returns
        -------
        SecretValue
            The resolved secret value together with its metadata.

        Raises
        ------
        VaultProviderError
            When the secret cannot be retrieved for any reason.
        """

    @abstractmethod
    async def close(self) -> None:
        """Release any resources held by this provider (e.g. HTTP connections)."""


class VaultProviderError(Exception):
    """Raised when a vault provider operation fails."""

    def __init__(self, message: str, *, provider: str, secret_id: str = "", cause: BaseException | None = None) -> None:
        super().__init__(message)
        self.provider = provider
        self.secret_id = secret_id
        self.cause = cause

    def __str__(self) -> str:
        base = super().__str__()
        parts = [f"[{self.provider}]", base]
        if self.secret_id:
            parts.insert(1, f"(secret_id={self.secret_id})")
        if self.cause:
            parts.append(f"caused by: {self.cause}")
        return " ".join(parts)

# Made with Bob
