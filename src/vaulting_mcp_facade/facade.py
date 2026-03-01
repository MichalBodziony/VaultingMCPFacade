"""Core facade logic: tool discovery, argument schema transformation, and request forwarding.

Transformation rules
--------------------
For every tool advertised by the subject MCP server, the facade inspects the
``tool_secrets`` configuration to determine which arguments are secrets.

For each secret argument ``<arg>`` the facade:
1. Removes ``<arg>`` from the exposed input schema.
2. Adds two replacement arguments:
   - ``<Arg>SecretId``   – the vault secret identifier (UUID / name).
   - ``<Arg>SecretPath`` – the dot-separated field path inside the secret
                           payload that holds the actual value.

At call time the facade:
1. Resolves each secret reference via the configured vault provider.
2. Reconstructs the full argument dict (non-secret args pass through unchanged).
3. Forwards the call to the subject MCP server.
"""

from __future__ import annotations

import copy
import logging
from typing import Any

from mcp.types import Tool

from vaulting_mcp_facade.config import FacadeConfig, SecretArgMapping, ToolSecretConfig
from vaulting_mcp_facade.vault.base import VaultProvider

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Naming helpers
# ---------------------------------------------------------------------------

def _secret_id_arg(original: str) -> str:
    """Return the *SecretId* argument name for *original*."""
    return f"{original[0].upper()}{original[1:]}SecretId"


def _secret_path_arg(original: str) -> str:
    """Return the *SecretPath* argument name for *original*."""
    return f"{original[0].upper()}{original[1:]}SecretPath"


# ---------------------------------------------------------------------------
# Schema transformation
# ---------------------------------------------------------------------------

def _build_facade_schema(
    original_schema: dict[str, Any],
    secret_mappings: list[SecretArgMapping],
) -> dict[str, Any]:
    """Return a new JSON Schema dict with secret args replaced by vault-reference pairs.

    Parameters
    ----------
    original_schema:
        The ``inputSchema`` dict from the subject MCP tool.
    secret_mappings:
        The list of :class:`~vaulting_mcp_facade.config.SecretArgMapping` for
        this tool.

    Returns
    -------
    dict
        A deep-copied, modified JSON Schema suitable for exposing via the facade.
    """
    schema = copy.deepcopy(original_schema)
    properties: dict[str, Any] = schema.setdefault("properties", {})
    required: list[str] = schema.get("required", [])

    secret_arg_names = {m.original_arg for m in secret_mappings}

    for mapping in secret_mappings:
        orig = mapping.original_arg
        desc_prefix = mapping.description or f"Vault reference for the '{orig}' secret"

        # Remove the original secret argument
        properties.pop(orig, None)
        if orig in required:
            required.remove(orig)

        # Add SecretId replacement
        id_arg = _secret_id_arg(orig)
        properties[id_arg] = {
            "type": "string",
            "description": f"{desc_prefix} – vault secret ID (UUID or name)",
        }

        # Add SecretPath replacement
        path_arg = _secret_path_arg(orig)
        properties[path_arg] = {
            "type": "string",
            "description": (
                f"{desc_prefix} – dot-separated field path inside the secret payload "
                "(e.g. 'payload' or 'credentials.password')"
            ),
        }

        # Both replacement args are required if the original was required
        # (or if it was not listed in required at all, treat as required by default)
        required.append(id_arg)
        required.append(path_arg)

    schema["required"] = required
    return schema


# ---------------------------------------------------------------------------
# FacadeEngine
# ---------------------------------------------------------------------------

class FacadeEngine:
    """Orchestrates tool discovery, schema transformation, and call forwarding.

    Parameters
    ----------
    config:
        The validated :class:`~vaulting_mcp_facade.config.FacadeConfig`.
    vault_provider:
        An initialised vault provider instance.
    """

    def __init__(self, config: FacadeConfig, vault_provider: VaultProvider) -> None:
        self._config = config
        self._vault = vault_provider
        # Index tool_secrets by tool name for O(1) lookup
        self._tool_secret_index: dict[str, ToolSecretConfig] = {
            ts.tool_name: ts for ts in config.tool_secrets
        }

    # ------------------------------------------------------------------
    # Tool schema transformation
    # ------------------------------------------------------------------

    def transform_tools(self, subject_tools: list[Tool]) -> list[Tool]:
        """Return a list of :class:`~mcp.types.Tool` objects with secret args replaced.

        Tools that have no entry in ``tool_secrets`` are returned unchanged.
        """
        result: list[Tool] = []
        for tool in subject_tools:
            ts_config = self._tool_secret_index.get(tool.name)
            if ts_config is None:
                # No secret transformation needed – pass through as-is
                result.append(tool)
                logger.debug("Tool '%s': no secret args configured, passing through", tool.name)
            else:
                facade_schema = _build_facade_schema(
                    tool.inputSchema,  # type: ignore[arg-type]
                    ts_config.secret_args,
                )
                facade_tool = Tool(
                    name=tool.name,
                    description=tool.description,
                    inputSchema=facade_schema,
                )
                result.append(facade_tool)
                secret_names = [m.original_arg for m in ts_config.secret_args]
                logger.debug(
                    "Tool '%s': replaced secret args %s with vault references",
                    tool.name,
                    secret_names,
                )
        return result

    # ------------------------------------------------------------------
    # Argument resolution
    # ------------------------------------------------------------------

    async def resolve_arguments(
        self,
        tool_name: str,
        facade_arguments: dict[str, Any],
    ) -> dict[str, Any]:
        """Resolve vault references in *facade_arguments* and return the full
        argument dict ready to be forwarded to the subject MCP server.

        For each secret arg declared in ``tool_secrets``:
        - Reads ``<Arg>SecretId`` and ``<Arg>SecretPath`` from *facade_arguments*.
        - Fetches the secret value from the vault.
        - Inserts the resolved value under the original argument name.
        - Removes the ``*SecretId`` / ``*SecretPath`` keys.

        All other arguments are passed through unchanged.

        Parameters
        ----------
        tool_name:
            Name of the tool being called.
        facade_arguments:
            Arguments as received by the facade (with vault reference keys).

        Returns
        -------
        dict
            Arguments with vault references replaced by actual secret values.
        """
        ts_config = self._tool_secret_index.get(tool_name)
        if ts_config is None:
            # No secret args for this tool – forward as-is
            return facade_arguments

        resolved = dict(facade_arguments)

        for mapping in ts_config.secret_args:
            orig = mapping.original_arg
            id_key = _secret_id_arg(orig)
            path_key = _secret_path_arg(orig)

            secret_id: str | None = resolved.pop(id_key, None)
            secret_path: str | None = resolved.pop(path_key, None)

            if secret_id is None or secret_path is None:
                raise ValueError(
                    f"Tool '{tool_name}': missing vault reference arguments "
                    f"'{id_key}' and/or '{path_key}' in the call arguments."
                )

            logger.debug(
                "Resolving secret for arg '%s': id=%s path=%s", orig, secret_id, secret_path
            )
            secret_value = await self._vault.get_secret(secret_id, secret_path)
            resolved[orig] = secret_value.value
            logger.debug("Secret for arg '%s' resolved successfully", orig)

        return resolved

# Made with Bob
