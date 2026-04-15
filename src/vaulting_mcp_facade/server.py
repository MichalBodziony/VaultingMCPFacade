"""Main entry point for the VaultingMCPFacade MCP server.

The server:
1. Reads its configuration from the path given in the ``VAULTING_MCP_CONFIG``
   environment variable (defaults to ``config.yaml`` in the current directory).
2. Opens the stdio transport immediately so the MCP client can connect.
3. On the first ``tools/list`` request, connects to the subject MCP server,
   discovers its tools, and transforms their schemas (lazy initialisation).
4. On each tool call, resolves vault references, then forwards the call to the
   subject server and streams the result back to the caller.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from typing import Any

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import (
    CallToolResult,
    TextContent,
    Tool,
)

from vaulting_mcp_facade.config import FacadeConfig, load_config
from vaulting_mcp_facade.facade import FacadeEngine
from vaulting_mcp_facade.subject_client import SubjectMCPClient
from vaulting_mcp_facade.vault import create_vault_provider
from vaulting_mcp_facade.vault.base import VaultProvider

logger = logging.getLogger(__name__)

_CONFIG_ENV_VAR = "VAULTING_MCP_CONFIG"
_DEFAULT_CONFIG_PATH = "config.yaml"


def _configure_logging() -> None:
    log_level = os.environ.get("VAULTING_MCP_LOG_LEVEL", "WARNING").upper()
    logging.basicConfig(
        level=getattr(logging, log_level, logging.WARNING),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        stream=sys.stderr,
    )


class _FacadeState:
    """Holds lazily-initialised facade state shared across request handlers."""

    def __init__(self, config: FacadeConfig, vault_provider: VaultProvider) -> None:
        self.config = config
        self.vault_provider = vault_provider
        self._subject_client: SubjectMCPClient | None = None
        self._engine: FacadeEngine | None = None
        self._facade_tools: list[Tool] = []
        self._ready = asyncio.Event()
        self._init_lock = asyncio.Lock()
        self._init_error: Exception | None = None

    async def ensure_ready(self) -> None:
        """Connect to the subject MCP and discover tools (idempotent)."""
        if self._ready.is_set():
            return
        async with self._init_lock:
            if self._ready.is_set():
                return
            try:
                self._subject_client = SubjectMCPClient(self.config.subject_mcp)
                await self._subject_client.connect()
                subject_tools = await self._subject_client.list_tools()
                logger.info("Discovered %d tool(s) from subject MCP server", len(subject_tools))
                self._engine = FacadeEngine(self.config, self.vault_provider)
                self._facade_tools = self._engine.transform_tools(subject_tools)
                logger.info(
                    "VaultingMCPFacade ready – exposing %d tool(s)", len(self._facade_tools)
                )
            except Exception as exc:
                self._init_error = exc
                logger.error("Failed to initialise subject MCP connection: %s", exc)
            finally:
                self._ready.set()

    @property
    def facade_tools(self) -> list[Tool]:
        return self._facade_tools

    @property
    def engine(self) -> FacadeEngine:
        if self._engine is None:
            raise RuntimeError("FacadeEngine not initialised")
        return self._engine

    @property
    def subject_client(self) -> SubjectMCPClient:
        if self._subject_client is None:
            raise RuntimeError("SubjectMCPClient not initialised")
        return self._subject_client

    async def close(self) -> None:
        if self._subject_client is not None:
            await self._subject_client.close()
        await self.vault_provider.close()


async def run_server(config: FacadeConfig) -> None:
    """Build and run the facade MCP server until the transport closes."""

    vault_provider = create_vault_provider(config.vault)
    state = _FacadeState(config, vault_provider)
    server = Server(config.server_name)

    # ----------------------------------------------------------------
    # Register MCP handlers
    # ----------------------------------------------------------------

    @server.list_tools()
    async def handle_list_tools() -> list[Tool]:
        await state.ensure_ready()
        return state.facade_tools

    @server.call_tool()
    async def handle_call_tool(
        name: str, arguments: dict[str, Any] | None
    ) -> list[TextContent]:
        await state.ensure_ready()

        if state._init_error is not None:
            return [
                TextContent(
                    type="text",
                    text=f"Facade initialisation failed: {state._init_error}",
                )
            ]

        args = arguments or {}
        try:
            resolved_args = await state.engine.resolve_arguments(name, args)
        except Exception as exc:
            logger.error("Failed to resolve vault references for tool '%s': %s", name, exc)
            return [
                TextContent(
                    type="text",
                    text=f"Error resolving vault references: {exc}",
                )
            ]

        try:
            result: CallToolResult = await state.subject_client.call_tool(name, resolved_args)
        except Exception as exc:
            logger.error("Subject MCP call failed for tool '%s': %s", name, exc)
            return [
                TextContent(
                    type="text",
                    text=f"Error calling subject MCP tool '{name}': {exc}",
                )
            ]

        # Forward the content list from the subject result directly
        return result.content  # type: ignore[return-value]

    # ----------------------------------------------------------------
    # Eagerly connect to the subject MCP server before opening stdio
    # so that tools are available on the very first tools/list request.
    # ----------------------------------------------------------------
    await state.ensure_ready()

    # ----------------------------------------------------------------
    # Open stdio transport and serve
    # ----------------------------------------------------------------
    try:
        async with stdio_server() as (read_stream, write_stream):
            await server.run(
                read_stream,
                write_stream,
                server.create_initialization_options(),
            )
    finally:
        await state.close()


def main() -> None:
    """CLI entry point."""
    _configure_logging()

    config_path = os.environ.get(_CONFIG_ENV_VAR, _DEFAULT_CONFIG_PATH)
    logger.info("Loading configuration from: %s", config_path)

    try:
        config = load_config(config_path)
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        print(
            f"Set the {_CONFIG_ENV_VAR} environment variable to point to your config.yaml",
            file=sys.stderr,
        )
        sys.exit(1)
    except Exception as exc:
        print(f"ERROR loading configuration: {exc}", file=sys.stderr)
        sys.exit(1)

    try:
        asyncio.run(run_server(config))
    except KeyboardInterrupt:
        logger.info("VaultingMCPFacade stopped by user")


if __name__ == "__main__":
    main()

# Made with Bob
