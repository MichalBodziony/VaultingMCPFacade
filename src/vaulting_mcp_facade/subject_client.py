"""Async client wrapper around the subject (facaded) MCP server.

This module is responsible for:
1. Launching / connecting to the subject MCP server.
2. Discovering its tools (name, description, input schema).
3. Forwarding tool-call requests and returning the raw results.
"""

from __future__ import annotations

import logging
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.sse import sse_client
from mcp.types import Tool

from vaulting_mcp_facade.config import (
    SSESubjectMCPConfig,
    StdioSubjectMCPConfig,
    SubjectMCPConfig,
    SubjectMCPTransport,
)

logger = logging.getLogger(__name__)


class SubjectMCPClient:
    """Manages a connection to the subject MCP server and exposes its tools.

    Usage (async context manager)::

        async with SubjectMCPClient(config) as client:
            tools = await client.list_tools()
            result = await client.call_tool("getData", {"host": "...", ...})
    """

    def __init__(self, config: SubjectMCPConfig) -> None:
        self._config = config
        self._session: ClientSession | None = None
        self._exit_stack_cm: Any = None  # holds the context manager for cleanup

    # ------------------------------------------------------------------
    # Context manager protocol
    # ------------------------------------------------------------------

    async def __aenter__(self) -> "SubjectMCPClient":
        await self.connect()
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self.close()

    # ------------------------------------------------------------------
    # Connection management
    # ------------------------------------------------------------------

    async def connect(self) -> None:
        """Establish a connection to the subject MCP server."""
        if isinstance(self._config, StdioSubjectMCPConfig):
            await self._connect_stdio()
        elif isinstance(self._config, SSESubjectMCPConfig):
            await self._connect_sse()
        else:
            raise NotImplementedError(
                f"Unsupported subject MCP transport: {self._config.transport}"
            )

    async def _connect_stdio(self) -> None:
        cfg: StdioSubjectMCPConfig = self._config  # type: ignore[assignment]
        import os

        env = {**os.environ, **cfg.env} if cfg.env else None
        server_params = StdioServerParameters(
            command=cfg.command,
            args=cfg.args,
            env=env,
        )
        logger.debug(
            "Connecting to subject MCP via stdio: %s %s", cfg.command, " ".join(cfg.args)
        )
        # stdio_client is an async context manager that yields (read, write) streams
        self._exit_stack_cm = stdio_client(server_params)
        read, write = await self._exit_stack_cm.__aenter__()
        self._session = ClientSession(read, write)
        await self._session.__aenter__()
        await self._session.initialize()
        logger.info("Connected to subject MCP server via stdio")

    async def _connect_sse(self) -> None:
        cfg: SSESubjectMCPConfig = self._config  # type: ignore[assignment]
        logger.debug("Connecting to subject MCP via SSE: %s", cfg.url)
        self._exit_stack_cm = sse_client(cfg.url, headers=cfg.headers)
        read, write = await self._exit_stack_cm.__aenter__()
        self._session = ClientSession(read, write)
        await self._session.__aenter__()
        await self._session.initialize()
        logger.info("Connected to subject MCP server via SSE: %s", cfg.url)

    async def close(self) -> None:
        """Cleanly shut down the connection to the subject MCP server."""
        if self._session is not None:
            try:
                await self._session.__aexit__(None, None, None)
            except Exception:
                logger.debug("Error closing subject MCP session", exc_info=True)
            self._session = None

        if self._exit_stack_cm is not None:
            try:
                await self._exit_stack_cm.__aexit__(None, None, None)
            except Exception:
                logger.debug("Error closing subject MCP transport", exc_info=True)
            self._exit_stack_cm = None

    # ------------------------------------------------------------------
    # Tool operations
    # ------------------------------------------------------------------

    def _require_session(self) -> ClientSession:
        if self._session is None:
            raise RuntimeError(
                "SubjectMCPClient is not connected. "
                "Use 'async with SubjectMCPClient(config) as client:' or call connect() first."
            )
        return self._session

    async def list_tools(self) -> list[Tool]:
        """Return the list of tools advertised by the subject MCP server."""
        session = self._require_session()
        response = await session.list_tools()
        logger.debug("Subject MCP advertises %d tool(s)", len(response.tools))
        return response.tools

    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> Any:
        """Forward a tool call to the subject MCP server and return its result.

        Parameters
        ----------
        tool_name:
            Name of the tool to invoke on the subject MCP server.
        arguments:
            Resolved argument dict (secrets already substituted with real values).

        Returns
        -------
        Any
            The raw ``CallToolResult`` from the MCP SDK.
        """
        session = self._require_session()
        logger.debug("Forwarding tool call '%s' to subject MCP", tool_name)
        result = await session.call_tool(tool_name, arguments)
        return result

# Made with Bob
