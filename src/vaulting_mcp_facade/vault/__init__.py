"""Vault provider package."""

from vaulting_mcp_facade.vault.base import VaultProvider, SecretValue
from vaulting_mcp_facade.vault.factory import create_vault_provider

__all__ = ["VaultProvider", "SecretValue", "create_vault_provider"]

# Made with Bob
