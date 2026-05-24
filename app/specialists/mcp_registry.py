"""Registry of the six MCP tool servers we ship.

Each entry is a stable name + how to spawn the server. Specialist
definitions reference servers by name; the runner resolves names here.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class McpServerSpec:
    name: str
    command: str
    args: tuple[str, ...]


def _python_module(module: str) -> McpServerSpec:
    """Helper -- spawn `python -m <module>` using THIS venv's interpreter."""
    return McpServerSpec(
        name=module.split(".")[-2],  # "mcp_servers.crew_db.server" -> "crew_db"
        command=sys.executable,
        args=("-m", module),
    )


MCP_SERVERS: dict[str, McpServerSpec] = {
    "crew_db":       _python_module("mcp_servers.crew_db.server"),
    "cert_registry": _python_module("mcp_servers.cert_registry.server"),
    "visa_rules":    _python_module("mcp_servers.visa_rules.server"),
    "notify":        _python_module("mcp_servers.notify.server"),
    "port_rules":    _python_module("mcp_servers.port_rules.server"),
    "flight_api":    _python_module("mcp_servers.flight_api.server"),
}
