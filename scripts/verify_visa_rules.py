"""End-to-end verification for the visa_rules MCP server.

Drives every requirement branch and the not-found path. Runs against
the canonical seed (load with `.\\make.ps1 seed` first).

Run:
    uv run python -m scripts.verify_visa_rules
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
        args=["-m", "mcp_servers.visa_rules.server"],
    )

    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            tools = await session.list_tools()
            tool_names = sorted(t.name for t in tools.tools)
            print("tools:", tool_names)
            assert tool_names == ["check_visa"], (
                f"unexpected tool surface: {tool_names}"
            )

            # --- transit_visa (the demo path: Filipino mariner -> Singapore) ---
            r = await session.call_tool(
                "check_visa",
                {"nationality": "Philippines", "destination_country": "Singapore"},
            )
            data = _scalar(r)
            print("PH -> SG:", {k: data[k] for k in ("found", "requirement")})
            assert data["found"] is True
            assert data["requirement"] == "transit_visa"
            assert data["rule"]["lead_time_days"] == 5

            # --- visa_required (Filipino -> US, 30-day lead) ---
            r = await session.call_tool(
                "check_visa",
                {"nationality": "Philippines", "destination_country": "United States"},
            )
            data = _scalar(r)
            print("PH -> US:", {k: data[k] for k in ("found", "requirement")})
            assert data["found"] is True
            assert data["requirement"] == "visa_required"
            assert data["rule"]["lead_time_days"] == 30

            # --- visa_free (Filipino -> UAE) ---
            r = await session.call_tool(
                "check_visa",
                {"nationality": "Philippines", "destination_country": "UAE"},
            )
            data = _scalar(r)
            print("PH -> AE:", {k: data[k] for k in ("found", "requirement")})
            assert data["found"] is True
            assert data["requirement"] == "visa_free"
            assert data["rule"]["lead_time_days"] is None

            # --- visa_free, EU nationality (Bulgarian -> Singapore) ---
            r = await session.call_tool(
                "check_visa",
                {"nationality": "Bulgaria", "destination_country": "Singapore"},
            )
            data = _scalar(r)
            print("BG -> SG:", {k: data[k] for k in ("found", "requirement")})
            assert data["found"] is True
            assert data["requirement"] == "visa_free"

            # --- not found: no rule on file ---
            r = await session.call_tool(
                "check_visa",
                {"nationality": "Brazil", "destination_country": "Singapore"},
            )
            data = _scalar(r)
            print("BR -> SG:", {k: data[k] for k in ("found", "requirement")})
            assert data["found"] is False
            assert data["rule"] is None
            assert data["requirement"] is None

            # --- not found: unknown destination ---
            r = await session.call_tool(
                "check_visa",
                {"nationality": "Philippines", "destination_country": "Antarctica"},
            )
            data = _scalar(r)
            print("PH -> Antarctica:", {k: data[k] for k in ("found", "requirement")})
            assert data["found"] is False

            # --- case-sensitive: lowercase nationality -> miss ---
            r = await session.call_tool(
                "check_visa",
                {"nationality": "philippines", "destination_country": "Singapore"},
            )
            data = _scalar(r)
            print("'philippines' -> SG (case test):",
                  {k: data[k] for k in ("found", "requirement")})
            assert data["found"] is False, (
                "lookups are case-sensitive by design; lowercase should miss"
            )

    print("\nALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
