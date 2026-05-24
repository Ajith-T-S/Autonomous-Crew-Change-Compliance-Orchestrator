"""End-to-end verification for the port_rules MCP server.

Exercises:
    1. Tool surface = exactly ['get_port_brief'].
    2. Unfiltered SGSIN -> all 4 seeded rules.
    3. Filipino mariner at SGSIN -> yellow fever filtered out (3 rules).
    4. Brazilian mariner at SGSIN -> yellow fever included (4 rules).
    5. NLRTM (Rotterdam) -> 3 rules, mix of embark_doc + restriction.
    6. Unknown port code -> port_exists=False, empty lists.
    7. embark_docs / restrictions are correctly partitioned.

Runs against the canonical seed.
"""

from __future__ import annotations

import asyncio
import sys
from typing import Any

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


def _scalar(result: Any) -> dict[str, Any]:
    assert result.structuredContent is not None, "expected structuredContent"
    assert not result.isError, f"tool returned isError: {result.content}"
    return dict(result.structuredContent)


async def main() -> int:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "mcp_servers.port_rules.server"],
    )

    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            tools = await session.list_tools()
            tool_names = sorted(t.name for t in tools.tools)
            print("tools:", tool_names)
            assert tool_names == ["get_port_brief"], (
                f"unexpected tool surface: {tool_names}"
            )

            # --- SGSIN, no nationality filter -> all 4 rules ---
            r = await session.call_tool("get_port_brief", {"port_code": "SGSIN"})
            data = _scalar(r)
            print("SGSIN (no filter): rule_count =", data["rule_count"])
            assert data["port_exists"] is True
            assert data["rule_count"] == 4
            ids = sorted([r["id"] for r in data["embark_docs"]]
                         + [r["id"] for r in data["restrictions"]])
            assert ids == ["P001", "P002", "P003", "P004"]
            # P002 is the yellow fever rule -> embark_doc; P003 shore leave -> restriction
            assert sorted(r["id"] for r in data["embark_docs"]) == ["P001", "P002", "P004"]
            assert [r["id"] for r in data["restrictions"]] == ["P003"]

            # --- Filipino mariner at SGSIN: yellow fever filtered OUT ---
            r = await session.call_tool(
                "get_port_brief",
                {"port_code": "SGSIN", "nationality": "Philippines"},
            )
            data = _scalar(r)
            print("SGSIN (PH): rule_count =", data["rule_count"])
            assert data["rule_count"] == 3
            all_ids = sorted([r["id"] for r in data["embark_docs"]]
                             + [r["id"] for r in data["restrictions"]])
            assert "P002" not in all_ids, "yellow fever rule should be filtered"
            assert all_ids == ["P001", "P003", "P004"]

            # --- Brazilian mariner at SGSIN: yellow fever INCLUDED ---
            r = await session.call_tool(
                "get_port_brief",
                {"port_code": "SGSIN", "nationality": "Brazil"},
            )
            data = _scalar(r)
            print("SGSIN (BR): rule_count =", data["rule_count"])
            assert data["rule_count"] == 4
            all_ids = sorted([r["id"] for r in data["embark_docs"]]
                             + [r["id"] for r in data["restrictions"]])
            assert "P002" in all_ids, "yellow fever rule should apply to BR"

            # --- NLRTM: 3 rules total, mix of kinds ---
            r = await session.call_tool("get_port_brief", {"port_code": "NLRTM"})
            data = _scalar(r)
            print("NLRTM: rule_count =", data["rule_count"])
            assert data["rule_count"] == 3
            assert sorted(r["id"] for r in data["embark_docs"]) == ["P005", "P006"]
            assert [r["id"] for r in data["restrictions"]] == ["P007"]

            # --- USHOU: 3 rules ---
            r = await session.call_tool("get_port_brief", {"port_code": "USHOU"})
            data = _scalar(r)
            print("USHOU: rule_count =", data["rule_count"])
            assert data["rule_count"] == 3
            assert sorted(r["id"] for r in data["embark_docs"]) == ["P008", "P009"]
            assert [r["id"] for r in data["restrictions"]] == ["P010"]

            # --- AEFJR: 3 rules ---
            r = await session.call_tool("get_port_brief", {"port_code": "AEFJR"})
            data = _scalar(r)
            print("AEFJR: rule_count =", data["rule_count"])
            assert data["rule_count"] == 3

            # --- unknown port code -> port_exists=False ---
            r = await session.call_tool(
                "get_port_brief", {"port_code": "XXXXX"}
            )
            data = _scalar(r)
            print("XXXXX:", {k: data[k] for k in ("port_exists", "rule_count")})
            assert data["port_exists"] is False
            assert data["rule_count"] == 0
            assert data["embark_docs"] == []
            assert data["restrictions"] == []

            # --- echo: nationality is round-tripped in the response ---
            r = await session.call_tool(
                "get_port_brief",
                {"port_code": "AEFJR", "nationality": "UAE"},
            )
            data = _scalar(r)
            assert data["nationality"] == "UAE"

    print("\nALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
