"""MCP client helpers for Aura.

Aura uses a strict skill registry and safe confirmations. The MCP client does not
execute arbitrary code or shell commands by itself: it only discovers server tools
and wraps them as generated skill manifests with risk-scored metadata.
"""

from __future__ import annotations

import json
import shlex
import subprocess
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Iterable

from aura.config import Settings

_DEFAULT_HEADERS = {"Accept": "application/json", "Content-Type": "application/json"}
DANGEROUS_TEXT = (
    "send", "sends", "sent", "delete", "remove", "destroy",
    "publish", "post", "upload", "pay", "purchase", "buy",
    "submit", "transfer", "charge", "email", "message",
    "write", "create", "install",
)


@dataclass
class MCPServerConfig:
    """User-configured MCP server entry from Aura settings.json."""

    server_id: str
    enabled: bool = True
    transport: str = "stdio"
    command: str = ""
    url: str = ""
    args: list[str] = field(default_factory=list)
    cwd: str | None = None
    timeout_seconds: float = 15.0
    headers: dict[str, str] = field(default_factory=dict)
    note: str = ""

    def __post_init__(self) -> None:
        self.server_id = str(self.server_id or "").strip()
        self.transport = (self.transport or "stdio").lower()
        self.command = str(self.command or "").strip()
        self.url = str(self.url or "").strip()
        self.args = [str(item) for item in (self.args or [])]
        self.timeout_seconds = float(self.timeout_seconds or 15.0)
        self.headers = {str(k): str(v) for k, v in (self.headers or {}).items()}
        if not self.server_id:
            raise ValueError("MCP server id is required")
        if self.transport not in {"stdio", "http"}:
            raise ValueError(f"unsupported MCP transport: {self.transport}")

    @classmethod
    def from_mapping(cls, raw: dict[str, Any]) -> "MCPServerConfig":
        return cls(
            server_id=str(raw.get("id") or raw.get("server_id") or ""),
            enabled=bool(raw.get("enabled", True)),
            transport=str(raw.get("transport") or raw.get("type") or "stdio"),
            command=str(raw.get("command") or ""),
            url=str(raw.get("url") or ""),
            args=list(raw.get("args") or []),
            cwd=raw.get("cwd"),
            timeout_seconds=float(raw.get("timeout_seconds") or 15.0),
            headers=dict(raw.get("headers") or {}),
            note=str(raw.get("note") or ""),
        )

    def to_mapping(self) -> dict[str, Any]:
        return {
            "id": self.server_id,
            "enabled": self.enabled,
            "transport": self.transport,
            "command": self.command,
            "url": self.url,
            "args": list(self.args),
            "cwd": self.cwd,
            "timeout_seconds": self.timeout_seconds,
            "headers": dict(self.headers),
            "note": self.note,
        }

    @property
    def argv(self) -> list[str]:
        if not self.command:
            return list(self.args)
        # Keep the configured executable literal to avoid mangling Windows paths
        # with backslashes. The `args` field holds additional CLI arguments.
        return [self.command, *self.args]


@dataclass
class MCPToolDefinition:
    """Tool description returned by an MCP server and wrapped as a generated skill."""

    server_id: str
    name: str
    description: str = ""
    input_schema: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.name = str(self.name or "").strip()
        self.server_id = str(self.server_id or "").strip()
        if not self.name:
            raise ValueError("MCP tool name is required")
        if not self.server_id:
            raise ValueError("MCP tool server id is required")
        self.description = str(self.description or "")
        self.input_schema = dict(self.input_schema or {})
        self.raw = dict(self.raw or {})

    @property
    def skill_id(self) -> str:
        token = f"mcp_{self.server_id}_{self.name}"
        return "".join(ch if ch.islower() or ch.isdigit() or ch == "_" else "_" for ch in token)

    @property
    def displayed_name(self) -> str:
        return f"mcp.{self.server_id}.{self.name}"

    @property
    def risk_level(self) -> int:
        text = f"{self.name} {self.description}".lower()
        if any(keyword in text for keyword in (
            "send", "delete", "remove", "publish", "upload", "post",
            "pay", "purchase", "buy", "charge", "transfer", "submit",
        )):
            return 3
        return 2

    @property
    def confirmation_phrase(self) -> str | None:
        if self.risk_level >= 3:
            return f"CONFIRMO MCP {self.name}"
        return None

    def to_skill_manifest(self) -> dict[str, Any]:
        parameters = dict(self.input_schema or {})
        parameters.setdefault("type", "object")
        parameters.setdefault("properties", {})
        parameters.setdefault("required", [])
        parameters.setdefault("additionalProperties", False)
        schema = {
            "name": self.displayed_name,
            "description": self.description or "MCP tool",
            "aliases": {
                "es": [self.displayed_name, self.name],
                "en": [self.displayed_name, self.name],
            },
            "parameters": parameters,
            "risk_level": self.risk_level,
            "required_permissions": [],
            "confirmation_required": self.risk_level >= 2,
            "confirmation_locked": self.risk_level >= 3,
            "timeout_seconds": 20.0,
            "network_domains": [],
            "skill": self.skill_id,
            "skill_id": self.skill_id,
        }
        if self.risk_level >= 3:
            schema["confirmation_phrase_template"] = self.confirmation_phrase
        return schema


class MCPClient:
    """Small, safe client for MCP servers over stdio or HTTP."""

    def __init__(self, settings: Settings | None = None):
        self._settings = settings or Settings()
        self._lock = threading.RLock()

    @property
    def settings(self) -> Settings:
        return self._settings

    def enabled_servers(self) -> list[MCPServerConfig]:
        raw = self.settings.get("mcp_servers", [])
        if not isinstance(raw, list):
            return []
        servers: list[MCPServerConfig] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            cfg = MCPServerConfig.from_mapping(item)
            if cfg.enabled:
                servers.append(cfg)
        return servers

    def discover_mcp_tools(self, server_id: str | None = None) -> dict[str, list[MCPToolDefinition]]:
        discovered: dict[str, list[MCPToolDefinition]] = {}
        for server in self.enabled_servers():
            if server_id is not None and server.server_id != server_id:
                continue
            discovered[server.server_id] = self.discover_server(server)
        return discovered

    def discover_server(self, server: MCPServerConfig | str) -> list[MCPToolDefinition]:
        config = self._resolve_server(server)
        if config.transport == "stdio":
            result = self._call_stdio(config, "initialize", {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "Aura", "version": "1.0"},
            })
            if "result" not in result:
                raise RuntimeError(f"initialize failed for {config.server_id}: {result}")
            response = self._call_stdio(config, "tools/list", {})
            tools = response.get("result", {}).get("tools", [])
        elif config.transport == "http":
            if not config.url:
                raise ValueError(f"HTTP MCP server {config.server_id} is missing a URL")
            response = self._call_http(config, "initialize", {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "Aura", "version": "1.0"},
            })
            if "result" not in response:
                raise RuntimeError(f"initialize failed for {config.server_id}: {response}")
            response = self._call_http(config, "tools/list", {})
            tools = response.get("result", {}).get("tools", [])
        else:
            raise ValueError(f"unsupported MCP transport: {config.transport}")

        definitions: list[MCPToolDefinition] = []
        for item in tools:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            definitions.append(MCPToolDefinition(
                server_id=config.server_id,
                name=name,
                description=str(item.get("description") or ""),
                input_schema=dict(item.get("inputSchema") or {}),
                raw=item,
            ))
        return definitions

    def call_tool(self, server_id: str, tool_name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        server = self._resolve_server(server_id)
        payload = {"name": tool_name, "arguments": arguments or {}}
        if server.transport == "stdio":
            response = self._call_stdio(server, "tools/call", payload)
        else:
            response = self._call_http(server, "tools/call", payload)
        if "error" in response:
            raise RuntimeError(f"MCP tool call failed: {response['error']}")
        return response.get("result", {})

    def _resolve_server(self, server: MCPServerConfig | str) -> MCPServerConfig:
        if isinstance(server, MCPServerConfig):
            return server
        for cfg in self.enabled_servers():
            if cfg.server_id == server:
                return cfg
        raise KeyError(f"MCP server not found: {server}")

    def _call_stdio(self, server: MCPServerConfig, method: str, params: dict[str, Any]) -> dict[str, Any]:
        argv = server.argv
        if not argv:
            raise ValueError(f"MCP stdio server {server.server_id} has no executable configured")
        payload = self._encode_jsonrpc(method, params).encode("utf-8")
        framed = f"Content-Length: {len(payload)}\r\n\r\n".encode("utf-8") + payload
        completed = subprocess.run(
            argv,
            input=framed,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=server.cwd,
            timeout=max(1.0, server.timeout_seconds),
            text=False,
            check=False,
        )
        if completed.returncode not in (0, 1) and completed.stderr:
            raise RuntimeError(f"MCP stdio server exited with code {completed.returncode}: {completed.stderr.decode('utf-8', 'replace')}")
        if not completed.stdout:
            raise RuntimeError(f"MCP stdio server did not return a response for {method}")
        return self._decode_jsonrpc_response(completed.stdout)

    def _call_http(self, server: MCPServerConfig, method: str, params: dict[str, Any]) -> dict[str, Any]:
        request = urllib.request.Request(
            server.url,
            data=self._encode_jsonrpc(method, params).encode("utf-8"),
            headers={**_DEFAULT_HEADERS, **server.headers},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=max(1.0, server.timeout_seconds)) as response:
                payload = response.read()
        except urllib.error.HTTPError as exc:
            payload = exc.read()
        if not payload:
            raise RuntimeError(f"MCP HTTP server {server.server_id} returned no payload")
        return json.loads(payload.decode("utf-8"))

    def _encode_jsonrpc(self, method: str, params: dict[str, Any]) -> str:
        envelope = {
            "jsonrpc": "2.0",
            "id": int(time.monotonic() * 1000) % 1000000,
            "method": method,
            "params": params or {},
        }
        return json.dumps(envelope, ensure_ascii=False)

    @staticmethod
    def _decode_jsonrpc_response(raw: bytes) -> dict[str, Any]:
        if not raw:
            raise RuntimeError("empty response from MCP server")
        if raw.startswith(b"Content-Length:"):
            header, _, body = raw.partition(b"\r\n\r\n")
            if not body:
                raise RuntimeError("MCP stdio response missing body")
            for line in header.splitlines():
                if line.lower().startswith(b"content-length:"):
                    length = int(line.split(b":", 1)[1].strip())
                    body = raw[raw.find(b"\r\n\r\n") + 4:]
                    if len(body) < length:
                        raise RuntimeError("MCP stdio response truncated")
                    return json.loads(body[:length].decode("utf-8"))
        return json.loads(raw.decode("utf-8"))


def discover_mcp_tools(settings: Settings | None = None, server_id: str | None = None) -> dict[str, list[MCPToolDefinition]]:
    return MCPClient(settings=settings).discover_mcp_tools(server_id=server_id)


def tool_to_skill_manifest(tool: MCPToolDefinition) -> dict[str, Any]:
    return tool.to_skill_manifest()
