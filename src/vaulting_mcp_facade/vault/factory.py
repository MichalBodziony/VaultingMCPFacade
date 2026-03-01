"""Factory function for creating vault provider instances from configuration."""

from __future__ import annotations

from vaulting_mcp_facade.config import IBMCloudSecretsManagerConfig, VaultConfig, VaultProviderType
from vaulting_mcp_facade.vault.base import VaultProvider


def create_vault_provider(config: VaultConfig) -> VaultProvider:
    """Instantiate the appropriate :class:`~vaulting_mcp_facade.vault.base.VaultProvider`
    based on the supplied *config*.

    Parameters
    ----------
    config:
        A validated vault configuration object.  The ``provider_type``
        discriminator field determines which concrete provider is created.

    Returns
    -------
    VaultProvider
        A ready-to-use (but not yet connected) vault provider instance.

    Raises
    ------
    NotImplementedError
        When the ``provider_type`` is not yet supported.
    """
    if isinstance(config, IBMCloudSecretsManagerConfig):
        # Import here to avoid circular imports and to keep optional deps isolated
        from vaulting_mcp_facade.vault.ibm_cloud import IBMCloudSecretsManagerProvider

        return IBMCloudSecretsManagerProvider(config)

    raise NotImplementedError(
        f"Vault provider type '{getattr(config, 'provider_type', type(config))}' "
        "is not supported. Supported providers: "
        + ", ".join(p.value for p in VaultProviderType)
    )

# Made with Bob
