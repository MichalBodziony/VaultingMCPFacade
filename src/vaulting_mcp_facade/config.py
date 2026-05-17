"""Configuration schema and loader for VaultingMCPFacade."""

from __future__ import annotations

import os
from enum import Enum
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import AnyHttpUrl, BaseModel, Field, model_validator


class VaultProviderType(str, Enum):
    IBM_CLOUD_SECRETS_MANAGER = "ibm_cloud_secrets_manager"
    DOPPLER = "doppler"
    HASHICORP_VAULT = "hashicorp_vault"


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


class DopplerConfig(BaseModel):
    """Configuration for Doppler vault provider."""

    provider_type: Literal[VaultProviderType.DOPPLER] = VaultProviderType.DOPPLER
    # Doppler project name
    project: str = Field(..., description="Doppler project name")
    # Doppler config name (e.g., 'dev', 'prd', 'stg')
    config: str = Field(..., description="Doppler config name (e.g., 'dev', 'prd')")
    # Name of the environment variable holding the Doppler service token
    service_token_env_var: str = Field(
        default="DOPPLER_TOKEN",
        description="Environment variable name that holds the Doppler service token",
    )
    # Doppler API base URL (override for testing)
    api_url: str = Field(
        default="https://api.doppler.com",
        description="Doppler API base URL",
    )

    @property
    def service_token(self) -> str:
        value = os.environ.get(self.service_token_env_var)
        if not value:
            raise EnvironmentError(
                f"Environment variable '{self.service_token_env_var}' is not set. "
                "It must contain the Doppler service token for secret access."
            )
        return value


class HashiCorpVaultConfig(BaseModel):
    """Configuration for HashiCorp Vault provider."""

    provider_type: Literal[VaultProviderType.HASHICORP_VAULT] = VaultProviderType.HASHICORP_VAULT
    # Vault server address (e.g., "https://vault.example.com:8200")
    address: str = Field(..., description="HashiCorp Vault server address")
    # Authentication token
    token_env_var: str = Field(
        default="VAULT_TOKEN",
        description="Environment variable name that holds the Vault token",
    )
    # KV secrets engine mount path (default: "secret")
    mount_path: str = Field(
        default="secret",
        description="Mount path for the KV secrets engine",
    )
    # KV secrets engine version (v1 or v2)
    kv_version: Literal["v1", "v2"] = Field(
        default="v2",
        description="KV secrets engine version (v1 or v2)",
    )
    # TLS verification
    tls_verify: bool = Field(
        default=True,
        description="Verify TLS certificates",
    )
    # Optional: Path to CA certificate for TLS verification
    tls_ca_cert: str | None = Field(
        default=None,
        description="Path to CA certificate file for TLS verification",
    )
    # Namespace (Vault Enterprise feature)
    namespace: str | None = Field(
        default=None,
        description="Vault namespace (Enterprise feature)",
    )

    @property
    def token(self) -> str:
        value = os.environ.get(self.token_env_var)
        if not value:
            raise EnvironmentError(
                f"Environment variable '{self.token_env_var}' is not set. "
                "It must contain the HashiCorp Vault token for secret access."
            )
        return value


# Union type for vault providers
VaultConfig = IBMCloudSecretsManagerConfig | DopplerConfig | HashiCorpVaultConfig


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

class FacadeTransport(str, Enum):
    """Transport type for the facade server."""
    STDIO = "stdio"
    HTTP = "http"


class HTTPServerConfig(BaseModel):
    """Configuration for HTTP server with OAuth 2.1 authentication."""
    
    # Server settings
    host: str = Field(default="localhost", description="Host to bind the HTTP server")
    port: int = Field(default=3000, description="Port to bind the HTTP server")
    
    # OAuth 2.1 settings
    auth_host: str = Field(..., description="Authorization server host (e.g., localhost)")
    auth_port: int = Field(..., description="Authorization server port (e.g., 8080)")
    auth_realm: str = Field(default="master", description="Authorization server realm")
    
    # OAuth client credentials for token introspection
    oauth_client_id: str = Field(..., description="OAuth client ID for token introspection")
    oauth_client_secret: str = Field(..., description="OAuth client secret for token introspection")
    
    # MCP scope required for access
    mcp_scope: str = Field(default="mcp:tools", description="Required OAuth scope for MCP access")
    
    # Transport type
    transport: Literal["sse", "streamable-http"] = Field(
        default="streamable-http",
        description="HTTP transport type: 'sse' or 'streamable-http'"
    )
    
    @property
    def server_url(self) -> str:
        """Build the server URL."""
        return f"http://{self.host}:{self.port}"
    
    @property
    def auth_base_url(self) -> str:
        """Build the auth server base URL."""
        return f"http://{self.auth_host}:{self.auth_port}/realms/{self.auth_realm}/"
    
    def get_oauth_urls(self) -> dict[str, str]:
        """Create OAuth URLs based on configuration (Keycloak-style)."""
        from urllib.parse import urljoin
        
        auth_base = self.auth_base_url
        
        return {
            "issuer": auth_base,
            "introspection_endpoint": urljoin(auth_base, "protocol/openid-connect/token/introspect"),
            "authorization_endpoint": urljoin(auth_base, "protocol/openid-connect/auth"),
            "token_endpoint": urljoin(auth_base, "protocol/openid-connect/token"),
        }



class FacadeConfig(BaseModel):
    """Root configuration for VaultingMCPFacade."""

    # Facade server identity
    server_name: str = Field(
        default="vaulting-mcp-facade",
        description="Name exposed by this facade MCP server",
    )
    server_version: str = Field(default="0.1.0", description="Version of this facade server")
    
    # Transport configuration
    transport: FacadeTransport = Field(
        default=FacadeTransport.STDIO,
        description="Transport type: 'stdio' or 'http'"
    )
    
    # HTTP server configuration (required if transport is 'http')
    http_server: HTTPServerConfig | None = Field(
        default=None,
        description="HTTP server configuration with OAuth 2.1 (required if transport is 'http')"
    )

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
    
    @model_validator(mode="after")
    def validate_http_config(self) -> "FacadeConfig":
        """Validate that HTTP server config is provided when transport is HTTP."""
        if self.transport == FacadeTransport.HTTP and self.http_server is None:
            raise ValueError("http_server configuration is required when transport is 'http'")
        return self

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
                elif provider_type == VaultProviderType.DOPPLER or provider_type == "doppler":
                    data["vault"] = DopplerConfig(**vault)
                elif (
                    provider_type == VaultProviderType.HASHICORP_VAULT
                    or provider_type == "hashicorp_vault"
                ):
                    data["vault"] = HashiCorpVaultConfig(**vault)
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
