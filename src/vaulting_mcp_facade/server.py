"""Main entry point for the VaultingMCPFacade MCP server.

The server:
1. Reads its configuration from the path given in the ``VAULTING_MCP_CONFIG``
   environment variable (defaults to ``config.yaml`` in the current directory).
2. Opens either stdio or HTTP transport based on configuration.
3. For HTTP transport, implements OAuth 2.1 authentication via token introspection.
4. On the first ``tools/list`` request, connects to the subject MCP server,
   discovers its tools, and transforms their schemas (lazy initialisation).
5. On each tool call, resolves vault references, then forwards the call to the
   subject server and streams the result back to the caller.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from typing import Any

from mcp.server import Server
from mcp.server.auth.settings import AuthSettings
from mcp.server.stdio import stdio_server
from mcp.types import (
    CallToolResult,
    TextContent,
    Tool,
)
from pydantic import AnyHttpUrl

from vaulting_mcp_facade.config import FacadeConfig, FacadeTransport, load_config
from vaulting_mcp_facade.facade import FacadeEngine
from vaulting_mcp_facade.subject_client import SubjectMCPClient
from vaulting_mcp_facade.token_verifier import IntrospectionTokenVerifier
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
        self._ready: bool = False
        self._init_error: Exception | None = None
        self._init_task: asyncio.Task[None] | None = None

    async def ensure_ready(self) -> None:
        if self._ready:
            return
        
        # If initialization is already in progress, wait for it
        if self._init_task is not None and not self._init_task.done():
            try:
                await self._init_task
            except Exception:
                pass  # Error is stored in _init_error
            return
        
        # Start initialization if not already started
        if not self._ready and self._init_task is None:
            self._init_task = asyncio.create_task(self._initialize())
            try:
                await self._init_task
            except Exception:
                pass  # Error is stored in _init_error
    
    async def _initialize(self) -> None:
        """Internal initialization method that runs in a background task."""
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
            self._ready = True
        except Exception as exc:
            self._init_error = exc
            logger.error("Failed to initialise subject MCP connection: %s", exc)
            self._ready = True  # Mark as "ready" even on error to avoid retry loops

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


async def run_server_stdio(config: FacadeConfig) -> None:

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


def run_server_http_sync(config: FacadeConfig) -> None:
    """Build and run the facade MCP server with HTTP transport and OAuth 2.1 authentication.
    
    This is a synchronous wrapper that handles the async initialization and then
    runs the FastMCP server (which manages its own event loop).
    """
    
    if config.http_server is None:
        raise ValueError("HTTP server configuration is required for HTTP transport")
    
    from mcp.server.fastmcp.server import FastMCP
    
    # Create vault provider synchronously (doesn't need event loop)
    vault_provider = create_vault_provider(config.vault)
    
    # Create state with lazy initialization
    state = _FacadeState(config, vault_provider)
    
    # Get OAuth URLs from configuration
    oauth_urls = config.http_server.get_oauth_urls()
    
    # Create token verifier for OAuth 2.1 introspection
    token_verifier = IntrospectionTokenVerifier(
        introspection_endpoint=oauth_urls["introspection_endpoint"],
        server_url=config.http_server.server_url,
        client_id=config.http_server.oauth_client_id,
        client_secret=config.http_server.oauth_client_secret,
    )
    
    # Create FastMCP server with OAuth authentication
    app = FastMCP(
        name=config.server_name,
        instructions=f"{config.server_name} - Vaulting MCP Facade with OAuth 2.1 authentication",
        host=config.http_server.host,
        port=config.http_server.port,
        debug=True,
        streamable_http_path="/",
        stateless_http=True,  # Enable stateless mode - no session management required
        token_verifier=token_verifier,
        auth=AuthSettings(
            issuer_url=AnyHttpUrl(oauth_urls["issuer"]),
            required_scopes=[config.http_server.mcp_scope],
            resource_server_url=AnyHttpUrl(config.http_server.server_url),
        ),
    )
    
    # ----------------------------------------------------------------
    # Register handlers on the underlying MCP server to bypass FastMCP's
    # tool wrapping which doesn't work well with dynamic schemas
    # ----------------------------------------------------------------
    
    @app._mcp_server.list_tools()
    async def handle_list_tools() -> list[Tool]:
        """Return the list of transformed tools."""
        # Lazy initialization using background task to avoid cancel scope conflicts
        await state.ensure_ready()
        
        if state._init_error is not None:
            logger.error("Failed to initialize facade: %s", state._init_error)
            return []
        
        return state.facade_tools
    
    @app._mcp_server.call_tool()
    async def handle_call_tool(name: str, arguments: dict[str, Any] | None) -> list[TextContent]:
        """Handle tool calls with vault secret resolution."""
        # Lazy initialization using background task to avoid cancel scope conflicts
        await state.ensure_ready()
        
        if state._init_error is not None:
            return [
                TextContent(
                    type="text",
                    text=f"Facade initialization failed: {state._init_error}",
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
            # Forward the content list from the subject result directly
            return result.content  # type: ignore[return-value]
        except Exception as exc:
            import traceback
            error_details = traceback.format_exc()
            logger.error("Subject MCP call failed for tool '%s': %s\n%s", name, exc, error_details)
            return [
                TextContent(
                    type="text",
                    text=f"Error calling subject MCP tool '{name}': {exc}\n{error_details}",
                )
            ]
    
    logger.info("Starting HTTP server on %s:%s", config.http_server.host, config.http_server.port)
    logger.info("Authorization Server: %s", oauth_urls["issuer"])
    logger.info("Transport: %s", config.http_server.transport)
    
    # ----------------------------------------------------------------
    # Run the FastMCP server (it manages its own event loop)
    # ----------------------------------------------------------------
    try:
        app.run(transport=config.http_server.transport)
    finally:
        # Clean up state
        asyncio.run(state.close())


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
        if config.transport == FacadeTransport.STDIO:
            asyncio.run(run_server_stdio(config))
        elif config.transport == FacadeTransport.HTTP:
            # HTTP transport manages its own event loop
            run_server_http_sync(config)
        else:
            raise ValueError(f"Unsupported transport: {config.transport}")
    except KeyboardInterrupt:
        logger.info("VaultingMCPFacade stopped by user")


if __name__ == "__main__":
    main()

# Made with Bob
