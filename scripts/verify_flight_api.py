"""End-to-end verification for the flight_api MCP server.

Exercises:
    1. Tool surface = exactly ['search_flights', 'watch_status'].
    2. Search MNL->SIN on 2026-06-02 returns the two scheduled options
       (F001, F002), sorted by depart_at, F003-already-cancelled hidden.
    3. Search MNL->SIN on 2026-06-03 returns F004 only.
    4. Search on a route+date with no flights returns [].
    5. watch_status on F001 (cancel_after_watches=2):
       call 1 -> on_time (watch_count=1)
       call 2 -> cancelled, reason mentions 'injected'  (watch_count=2)
       call 3 -> still cancelled, watch_count=3
    6. watch_status on F002 (no cancel attribute) -> always on_time.
    7. watch_status on F003 (already cancelled in DB) -> cancelled,
       reason mentions 'registry'.
    8. watch_status on unknown flight -> found=False, state='unknown'.

Critically tests demo Phase 4: F001 looks fine, then cancels on the
second poll, forcing rebooking.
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


def _list(result: Any) -> list[dict[str, Any]]:
    sc = result.structuredContent
    assert sc is not None, "expected structuredContent"
    assert not result.isError, f"tool returned isError: {result.content}"
    assert "result" in sc, f"expected 'result' key, got {sc!r}"
    return list(sc["result"])


async def main() -> int:
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "mcp_servers.flight_api.server"],
    )

    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            tools = await session.list_tools()
            tool_names = sorted(t.name for t in tools.tools)
            print("tools:", tool_names)
            assert tool_names == ["search_flights", "watch_status"], (
                f"unexpected tool surface: {tool_names}"
            )

            # ---- search: MNL->SIN on 2026-06-02 ----
            r = await session.call_tool(
                "search_flights",
                {"origin": "MNL", "dest": "SIN",
                 "departure_date": "2026-06-02"},
            )
            rows = _list(r)
            ids = [f["id"] for f in rows]
            print("search MNL->SIN 2026-06-02:", ids)
            assert ids == ["F001", "F002"], f"unexpected: {ids}"
            # Each has a real price_usd string
            assert rows[0]["price_usd"] == "412.00"

            # ---- search: MNL->SIN on 2026-06-03 (F003 cancelled hidden) ----
            r = await session.call_tool(
                "search_flights",
                {"origin": "MNL", "dest": "SIN",
                 "departure_date": "2026-06-03"},
            )
            rows = _list(r)
            ids = [f["id"] for f in rows]
            print("search MNL->SIN 2026-06-03:", ids)
            assert ids == ["F004"], (
                f"F003 should be hidden (cancelled); got {ids}"
            )

            # ---- search: empty result ----
            r = await session.call_tool(
                "search_flights",
                {"origin": "XXX", "dest": "YYY",
                 "departure_date": "2026-06-02"},
            )
            rows = _list(r)
            print("search XXX->YYY:", rows)
            assert rows == []

            # ---- watch: F001 cancels on 2nd call ----
            r = await session.call_tool("watch_status", {"flight_id": "F001"})
            d = _scalar(r)
            print("watch F001 #1:", d["state"], "count=", d["watch_count"])
            assert d["found"] is True
            assert d["state"] == "on_time"
            assert d["watch_count"] == 1
            assert d["reason"] is None

            r = await session.call_tool("watch_status", {"flight_id": "F001"})
            d = _scalar(r)
            print("watch F001 #2:", d["state"], "count=", d["watch_count"],
                  "reason=", d["reason"])
            assert d["state"] == "cancelled", (
                "F001 should cancel on the 2nd watch per the demo trigger"
            )
            assert d["watch_count"] == 2
            assert "injected" in (d["reason"] or "").lower()

            # 3rd call: still cancelled, counter keeps climbing
            r = await session.call_tool("watch_status", {"flight_id": "F001"})
            d = _scalar(r)
            print("watch F001 #3:", d["state"], "count=", d["watch_count"])
            assert d["state"] == "cancelled"
            assert d["watch_count"] == 3

            # ---- watch: F002 has no cancel trigger, always on_time ----
            for i in range(1, 4):
                r = await session.call_tool(
                    "watch_status", {"flight_id": "F002"}
                )
                d = _scalar(r)
                assert d["state"] == "on_time"
                assert d["watch_count"] == i
            print("watch F002 x3: all on_time, counters 1/2/3")

            # ---- watch: F003 already cancelled in registry ----
            r = await session.call_tool("watch_status", {"flight_id": "F003"})
            d = _scalar(r)
            print("watch F003:", d["state"], "reason=", d["reason"])
            assert d["state"] == "cancelled"
            assert "registry" in (d["reason"] or "").lower()

            # ---- watch: unknown flight ----
            r = await session.call_tool("watch_status", {"flight_id": "F999"})
            d = _scalar(r)
            print("watch F999:", d["found"], d["state"])
            assert d["found"] is False
            assert d["state"] == "unknown"
            assert d["watch_count"] == 0

    print("\nALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
