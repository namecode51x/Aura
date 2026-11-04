"""Lightweight MCP client integration for Aura.

The package intentionally keeps the implementation narrow and dependency-free:
A server is represented by a config record, its tools are discovered via the
JSON-RPC 2.0 methods used by MCP, and each tool is turned into a generated
manifest/bridge compatible with Aura's skill registry.
"""

from .client import (
    MCPClient,
    MCPServerConfig,
    MCPToolDefinition,
    discover_mcp_tools,
    tool_to_skill_manifest,
)

__all__ = [
    "MCPClient",
    "MCPServerConfig",
    "MCPToolDefinition",
    "discover_mcp_tools",
    "tool_to_skill_manifest",
]
