"""Configuration schema and loader for VaultingMCPFacade."""

from __future__ import annotations

import os
from enum import Enum
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field, model_validator


class VaultProviderType(str, Enum):
    IBM_CLOUD_SECRETS_MANAGER = "ibm_cloud_secrets_manager"


class IBMCloudSecretsManagerConfig(BaseModel):
    """Configuration for IBM Cloud Secrets Manager vault provider."""

    provider_type: Literal[VaultProviderType.IBM_CLOUD_SECRETS_MANAGER] = (
        VaultProviderType.IBM_CLOUD_SECRETS_MANAGER
    )
    # Base URL of the IBM Cloud Secrets Manager instance
    # e.g. https://<instance-id>.us-south.secrets-manager.appdomain.cloud
    endpoint: str = Field(..., description="IBM Cloud Secrets Manager endpoint URL")
    # Name of the environment variable holding the IBM Cloud API key
    api_key_env_var: str = Field(
        default="IBM_CLOUD_API_KEY",
        description="Environment variable name that holds the IBM Cloud API key",
    )
    # IAM token endpoint (override for private endpoints / test)
    iam_token_url: str = Field(
        default="https://iam.cloud.ibm.com/identity/token",
        description="IBM Cloud IAM token endpoint",
    )

    @property
    def api_key(self) -> str:
        value = os.environ.get(self.api_key_env_var)
        if not value:
            raise EnvironmentError(
                f"Environment variable '{self.api_key_env_var}' is not set. "
                "It must contain the IBM Cloud API key for Secrets Manager access."
            )
        return value


# Union type for future vault providers
VaultConfig = IBMCloudSecretsManagerConfig


class SubjectMCPTransport(str, Enum):
    STDIO = "stdio"
    SSE = "sse"


class StdioSubjectMCPConfig(BaseModel):
    """Configuration for a subject (facaded) MCP server running via stdio."""

    transport: Literal[SubjectMCPTransport.STDIO] = SubjectMCPTransport.STDIO
    command: str = Field(..., description="Executable command to launch the subject MCP server")
    args: list[str] = Field(default_factory=list, description="Arguments for the command")
    env: dict[str, str] = Field(
        default_factory=dict,
        description="Additional environment variables for the subject MCP process",
    )


class SSESubjectMCPConfig(BaseModel):
    """Configuration for a subject (facaded) MCP server reachable via SSE."""

    transport: Literal[SubjectMCPTransport.SSE] = SubjectMCPTransport.SSE
    url: str = Field(..., description="SSE endpoint URL of the subject MCP server")
    headers: dict[str, str] = Field(
        default_factory=dict,
        description="HTTP headers to include in SSE requests",
    )


SubjectMCPConfig = StdioSubjectMCPConfig | SSESubjectMCPConfig


class SecretArgMapping(BaseModel):
    """Declares which argument of a tool is a secret and how it maps to vault references."""

    # Original argument name in the subject MCP tool
    original_arg: str = Field(..., description="Argument name in the subject MCP tool")
    # Human-readable description override for the secret reference args (optional)
    description: str | None = Field(
        default=None,
        description="Optional description override for the generated secret reference arguments",
    )


class ToolSecretConfig(BaseModel):
    """Per-tool secret argument configuration."""

    tool_name: str = Field(..., description="Name of the tool in the subject MCP")
    secret_args: list[SecretArgMapping] = Field(
        ..., description="List of arguments that are secrets"
    )


class FacadeConfig(BaseModel):
    """Root configuration for VaultingMCPFacade."""

    # Facade server identity
    server_name: str = Field(
        default="vaulting-mcp-facade",
        description="Name exposed by this facade MCP server",
    )
    server_version: str = Field(default="0.1.0", description="Version of this facade server")

    # Subject (facaded) MCP server
    subject_mcp: SubjectMCPConfig = Field(
        ..., description="Configuration for the subject MCP server being facaded"
    )

    # Vault provider
    vault: VaultConfig = Field(..., description="Vault provider configuration")

    # Per-tool secret argument overrides.
    # If a tool is not listed here, ALL its arguments are passed through as-is (no secret wrapping).
    # If a tool IS listed, only the declared secret_args are replaced with vault references.
    tool_secrets: list[ToolSecretConfig] = Field(
        default_factory=list,
        description=(
            "Per-tool secret argument declarations. "
            "Tools not listed here are forwarded without modification."
        ),
    )

    @model_validator(mode="before")
    @classmethod
    def _parse_discriminated_unions(cls, data: Any) -> Any:
        """Ensure discriminated union fields are parsed correctly from plain dicts."""
        if isinstance(data, dict):
            # Normalise subject_mcp
            subject = data.get("subject_mcp")
            if isinstance(subject, dict):
                transport = subject.get("transport", SubjectMCPTransport.STDIO)
                if transport == SubjectMCPTransport.STDIO or transport == "stdio":
                    data["subject_mcp"] = StdioSubjectMCPConfig(**subject)
                elif transport == SubjectMCPTransport.SSE or transport == "sse":
                    data["subject_mcp"] = SSESubjectMCPConfig(**subject)

            # Normalise vault
            vault = data.get("vault")
            if isinstance(vault, dict):
                provider_type = vault.get(
                    "provider_type", VaultProviderType.IBM_CLOUD_SECRETS_MANAGER
                )
                if (
                    provider_type == VaultProviderType.IBM_CLOUD_SECRETS_MANAGER
                    or provider_type == "ibm_cloud_secrets_manager"
                ):
                    data["vault"] = IBMCloudSecretsManagerConfig(**vault)
        return data


def load_config(path: str | Path) -> FacadeConfig:
    """Load and validate a YAML configuration file into a :class:`FacadeConfig`."""
    config_path = Path(path)
    if not config_path.exists():
        raise FileNotFoundError(f"Configuration file not found: {config_path}")

    with config_path.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)

    if not isinstance(raw, dict):
        raise ValueError(f"Configuration file must contain a YAML mapping, got: {type(raw)}")

    return FacadeConfig.model_validate(raw)

# Made with Bob
