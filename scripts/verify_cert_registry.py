"""End-to-end verification for the cert_registry MCP server.

Drives every branch of check_mariner:
    - all-green mariner with an expiring-soon medical (warning)
    - mariner with an expired STCW (blocker)
    - mariner with all certs valid and no warnings
    - mariner with no certificates at all (missing-required blockers)
    - unknown mariner id (mariner_exists=false)

Pins as_of to a fixed date so the assertions are stable regardless of
the system clock.

Run:
    uv run python -m scripts.verify_cert_registry
"""

from __future__ import annotations

import asyncio
import sys
from typing import Any

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

# Pin "today" for stable assertions. The cert fixture uses dates relative
# to this anchor (medical for M001 expires 2026-05-28, 5 days out).
AS_OF = "2026-05-23"


def _scalar(result: Any) -> dict[str, Any]:
    assert result.structuredContent is not None, "expected structuredContent"
    assert not result.isError, f"tool returned isError: {result.content}"
    return dict(result.structuredContent)


async def main() -> int:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "mcp_servers.cert_registry.server"],
    )

    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            tools = await session.list_tools()
            tool_names = sorted(t.name for t in tools.tools)
            print("tools:", tool_names)
            assert tool_names == ["check_mariner"], (
                f"unexpected tool surface: {tool_names}"
            )

            # --- M001: all valid, medical expires 2026-05-28 (5 days out) -> warning ---
            r = await session.call_tool(
                "check_mariner", {"mariner_id": "M001", "as_of": AS_OF}
            )
            data = _scalar(r)
            print("M001:", {k: data[k] for k in ("mariner_exists", "blockers", "warnings")})
            assert data["mariner_exists"] is True
            assert data["blockers"] == []
            assert data["warnings"] == ["medical"], f"got {data['warnings']}"
            kinds = sorted(c["kind"] for c in data["certificates"])
            assert kinds == ["medical", "stcw", "vaccination"]

            # --- M002: STCW expired -> blocker, no warnings ---
            r = await session.call_tool(
                "check_mariner", {"mariner_id": "M002", "as_of": AS_OF}
            )
            data = _scalar(r)
            print("M002:", {k: data[k] for k in ("mariner_exists", "blockers", "warnings")})
            assert data["mariner_exists"] is True
            assert data["blockers"] == ["stcw"], f"got {data['blockers']}"
            assert data["warnings"] == []

            # --- M003: all green, no warnings ---
            r = await session.call_tool(
                "check_mariner", {"mariner_id": "M003", "as_of": AS_OF}
            )
            data = _scalar(r)
            print("M003:", {k: data[k] for k in ("mariner_exists", "blockers", "warnings")})
            assert data["mariner_exists"] is True
            assert data["blockers"] == []
            assert data["warnings"] == []

            # --- M004: mariner exists, no certs -> all three required are blockers ---
            r = await session.call_tool(
                "check_mariner", {"mariner_id": "M004", "as_of": AS_OF}
            )
            data = _scalar(r)
            print("M004:", {k: data[k] for k in ("mariner_exists", "blockers", "warnings")})
            assert data["mariner_exists"] is True
            assert sorted(data["blockers"]) == ["medical", "stcw", "vaccination"]
            assert data["warnings"] == []
            assert data["certificates"] == []

            # --- M999: unknown mariner -> mariner_exists=false, all required as blockers ---
            r = await session.call_tool(
                "check_mariner", {"mariner_id": "M999", "as_of": AS_OF}
            )
            data = _scalar(r)
            print("M999:", {k: data[k] for k in ("mariner_exists", "blockers", "warnings")})
            assert data["mariner_exists"] is False
            assert sorted(data["blockers"]) == ["medical", "stcw", "vaccination"]
            assert data["certificates"] == []

            # --- M001 evaluated against a date AFTER medical expires:
            #     medical should now be a blocker, not just a warning. ---
            r = await session.call_tool(
                "check_mariner",
                {"mariner_id": "M001", "as_of": "2026-06-15"},
            )
            data = _scalar(r)
            print("M001 @2026-06-15:", {k: data[k] for k in ("blockers", "warnings")})
            assert data["blockers"] == ["medical"], f"got {data['blockers']}"
            assert data["warnings"] == []

    print("\nALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
