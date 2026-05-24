"""End-to-end verification for the crew_db MCP server.

Spawns the server as a real subprocess over stdio, performs an MCP
handshake, lists tools, and calls both lookup_mariner and list_mariners.

Run:
    uv run python -m scripts.verify_crew_db

Notes on FastMCP result shape:
    For pydantic-model returns, `result.structuredContent` is the model
    dict directly. For list returns, FastMCP wraps the list as
    `{"result": [...]}`. We prefer structuredContent over the human
    `content` list, which contains one TextContent per list item and
    is meant for display, not parsing.
"""

from __future__ import annotations

import asyncio
import sys
from typing import Any

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


def _scalar(result: Any) -> dict[str, Any]:
    """Pull the structured scalar (pydantic model) payload out."""
    assert result.structuredContent is not None, "expected structuredContent"
    assert not result.isError, f"tool returned isError: {result.content}"
    return dict(result.structuredContent)


def _list(result: Any) -> list[dict[str, Any]]:
    """Pull the structured list payload out (FastMCP wraps under 'result')."""
    sc = result.structuredContent
    assert sc is not None, "expected structuredContent"
    assert not result.isError, f"tool returned isError: {result.content}"
    assert "result" in sc, f"expected 'result' key in structured list, got {sc!r}"
    return list(sc["result"])


async def main() -> int:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "mcp_servers.crew_db.server"],
    )

    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            tools = await session.list_tools()
            tool_names = sorted(t.name for t in tools.tools)
            print("tools:", tool_names)
            assert tool_names == ["list_mariners", "lookup_mariner"], (
                f"unexpected tool surface: {tool_names}"
            )

            # --- lookup_mariner: hit ---
            r = await session.call_tool("lookup_mariner", {"mariner_id": "M001"})
            data = _scalar(r)
            print("lookup M001:", data)
            assert data["found"] is True
            assert data["mariner"]["id"] == "M001"
            assert data["mariner"]["rank"] == "Chief Engineer"
            assert data["mariner"]["nationality"] == "Philippines"

            # --- lookup_mariner: miss ---
            r = await session.call_tool("lookup_mariner", {"mariner_id": "M999"})
            data = _scalar(r)
            print("lookup M999:", data)
            assert data == {"found": False, "mariner": None}

            # --- list_mariners: filter by rank ---
            r = await session.call_tool("list_mariners", {"rank": "Chief Engineer"})
            rows = _list(r)
            ids = sorted(m["id"] for m in rows)
            print("list rank=Chief Engineer:", ids)
            assert ids == ["M001", "M002"], f"unexpected ids: {ids}"

            # --- list_mariners: filter by availability date ---
            r = await session.call_tool(
                "list_mariners",
                {"available_from": "2026-05-20"},
            )
            rows = _list(r)
            ids = sorted(m["id"] for m in rows)
            print("list available_from<=2026-05-20:", ids)
            assert ids == ["M001", "M003"], (
                f"expected M001 (avail 2026-05-15) and M003 (avail 2026-05-20), got {ids}"
            )

            # --- list_mariners: combined filter ---
            r = await session.call_tool(
                "list_mariners",
                {"rank": "Chief Engineer", "available_from": "2026-05-31"},
            )
            rows = _list(r)
            ids = sorted(m["id"] for m in rows)
            print("list rank=Chief Engineer & available_from<=2026-05-31:", ids)
            assert ids == ["M001"], f"unexpected ids: {ids}"

            # --- list_mariners: limit cap ---
            r = await session.call_tool("list_mariners", {"limit": 2})
            rows = _list(r)
            print("list limit=2 ->", len(rows), "rows")
            assert len(rows) == 2

            # --- list_mariners: no filters (returns everything we seeded) ---
            r = await session.call_tool("list_mariners", {})
            rows = _list(r)
            ids = sorted(m["id"] for m in rows)
            print("list (no filters):", ids)
            # Canonical seed has 8 mariners M001-M008; assert the demo-relevant
            # subset is present without locking in the exact total (so the
            # seed can grow without breaking this verifier).
            for required in ("M001", "M002", "M003", "M004"):
                assert required in ids, f"{required} missing from seed"
            assert len(ids) >= 4

    print("\nALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
