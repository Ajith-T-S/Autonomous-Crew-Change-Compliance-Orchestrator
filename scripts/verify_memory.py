"""Memory host-tool verification.

Exercises:
    1. read_memory(kind='procedural')          -- loads ALL .md files
    2. read_memory(kind='procedural', query='house_compliance.md')
                                               -- single-file filter
    3. read_memory(kind='episodic', vessel_id) -- empty vs populated
    4. read_memory(kind='semantic')            -- stub with 'note' explaining defer
    5. write_memory(kind='procedural', ...)    -- appends to learnings.md
    6. write_memory rejects unsupported kinds
    7. CCO_MEMORY_DIR env override works (so this test doesn't pollute
       the committed memory/learnings.md)

Uses a temp directory for memory throughout so the committed files are
untouched. Seeds a couple of runs rows for the episodic test, scoped to
a unique vessel_id, then cleans them up.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile
import uuid
from datetime import date
from pathlib import Path

# IMPORTANT: set CCO_MEMORY_DIR before importing app modules so the
# host_tools resolver picks it up. The seed memory files are copied
# into the temp dir during setup.
_TMPDIR = Path(tempfile.mkdtemp(prefix="cco_mem_test_"))
os.environ["CCO_MEMORY_DIR"] = str(_TMPDIR)

import json as _json  # noqa: E402

from sqlalchemy import text  # noqa: E402

from app.db import dispose_engine, session_scope  # noqa: E402
from app.logging_config import configure_logging  # noqa: E402
from app.orchestrator.host_tools import (  # noqa: E402
    HostContext,
    read_memory_handler,
    write_memory_handler,
)

configure_logging()


# Copy committed memory files into the temp dir so read_memory has
# something to find. The verifier won't touch the originals.
_REAL_MEMORY = Path(__file__).resolve().parents[1] / "memory"
if _REAL_MEMORY.exists():
    for f in _REAL_MEMORY.glob("*.md"):
        shutil.copy2(f, _TMPDIR / f.name)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_TEST_VESSEL_ID = f"V_TEST_{uuid.uuid4().hex[:6]}"
_TEST_RUN_IDS: list[str] = []


async def _seed_two_episodic_runs() -> None:
    """Insert two completed-looking runs for our test vessel."""
    for i in range(2):
        run_id = f"mem_test_{uuid.uuid4().hex[:6]}"
        _TEST_RUN_IDS.append(run_id)
        trigger_payload = {
            "type": "emergency",
            "vessel": {"id": _TEST_VESSEL_ID, "name": "Test Vessel",
                       "type": "Tanker", "flag": "XX"},
            "rank": "Chief Engineer",
            "embark": {"port": "Singapore", "port_code": "SGSIN",
                       "country": "Singapore",
                       "date": date(2026, 6, 1 + i).isoformat()},
        }
        plan = {
            "candidate": {"mariner_id": f"M00{i+1}",
                          "name": f"Test Mariner {i+1}",
                          "nationality": "Philippines"},
        }
        async with session_scope() as session:
            await session.execute(
                text(
                    """
                    INSERT INTO runs (id, trigger_type, trigger_payload,
                                       plan, status)
                    VALUES (:id, 'emergency',
                            CAST(:p AS json),
                            CAST(:plan AS json),
                            'plan_published')
                    """
                ),
                {
                    "id": run_id,
                    "p": _json.dumps(trigger_payload),
                    "plan": _json.dumps(plan),
                },
            )
            await session.commit()


async def _cleanup_runs() -> None:
    if not _TEST_RUN_IDS:
        return
    async with session_scope() as session:
        for rid in _TEST_RUN_IDS:
            await session.execute(
                text("DELETE FROM runs WHERE id = :id"), {"id": rid}
            )
        await session.commit()


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

async def test_procedural_all() -> None:
    print("\n--- Test 1: read_memory(kind='procedural') loads all files ---")
    ctx = HostContext(run_id="mem_test_proc_all")
    result_str = await read_memory_handler({"kind": "procedural"}, ctx)
    data = json.loads(result_str)
    print(f"  loaded files: {sorted(data['files'].keys())}")
    assert "house_compliance.md" in data["files"]
    assert "notification_templates.md" in data["files"]
    assert "learnings.md" in data["files"]
    # Sanity: house compliance content includes 'STCW'
    assert "STCW" in data["files"]["house_compliance.md"]
    assert data["directory"] == str(_TMPDIR)


async def test_procedural_filter() -> None:
    print("\n--- Test 2: read_memory(kind='procedural', query=...) filters ---")
    ctx = HostContext(run_id="mem_test_proc_filter")
    result_str = await read_memory_handler(
        {"kind": "procedural", "query": "house_compliance.md"}, ctx
    )
    data = json.loads(result_str)
    print(f"  loaded files: {list(data['files'].keys())}")
    assert list(data["files"].keys()) == ["house_compliance.md"]


async def test_episodic_empty() -> None:
    print("\n--- Test 3a: read_memory(kind='episodic') empty for unknown vessel ---")
    ctx = HostContext(run_id="mem_test_epi_empty")
    result_str = await read_memory_handler(
        {"kind": "episodic", "vessel_id": "V_NONEXISTENT_99"}, ctx
    )
    data = json.loads(result_str)
    print(f"  items: {len(data['items'])}")
    assert data["kind"] == "episodic"
    assert data["items"] == []


async def test_episodic_populated() -> None:
    print(f"\n--- Test 3b: read_memory(kind='episodic') sees seeded runs "
          f"for {_TEST_VESSEL_ID} ---")
    ctx = HostContext(run_id="mem_test_epi_pop")
    result_str = await read_memory_handler(
        {"kind": "episodic", "vessel_id": _TEST_VESSEL_ID}, ctx
    )
    data = json.loads(result_str)
    items = data["items"]
    print(f"  items returned: {len(items)}")
    print(f"  example item:   {items[0] if items else '(none)'}")
    assert len(items) == 2
    for it in items:
        assert it["status"] == "plan_published"
        assert it["rank"] == "Chief Engineer"
        assert it["embark_port"] == "Singapore"
        assert it["candidate_mariner_id"] in ("M001", "M002")


async def test_episodic_missing_vessel_id() -> None:
    print("\n--- Test 3c: read_memory(kind='episodic') without vessel_id errors cleanly ---")
    ctx = HostContext(run_id="mem_test_epi_err")
    result_str = await read_memory_handler({"kind": "episodic"}, ctx)
    data = json.loads(result_str)
    print(f"  response: {data}")
    assert "error" in data


async def test_semantic_stub() -> None:
    print("\n--- Test 4: read_memory(kind='semantic') is a graceful stub ---")
    ctx = HostContext(run_id="mem_test_sem")
    result_str = await read_memory_handler({"kind": "semantic"}, ctx)
    data = json.loads(result_str)
    print(f"  items={len(data['items'])}, note prefix: {data['note'][:50]!r}...")
    assert data["items"] == []
    assert "not wired" in data["note"]


async def test_write_memory_appends() -> None:
    print("\n--- Test 5: write_memory appends to learnings.md ---")
    ctx = HostContext(run_id="mem_test_write")
    path = _TMPDIR / "learnings.md"
    before_size = path.stat().st_size  # bytes on disk
    content = "Verifier test: PH -> SG transit visa lead time held at 5 days."
    result_str = await write_memory_handler(
        {"kind": "procedural", "content": content, "tag": "verifier_tag_abc"},
        ctx,
    )
    data = json.loads(result_str)
    print(f"  bytes_appended: {data['bytes_appended']}, "
          f"total_size: {data['total_size']}")
    # Use stat() for byte counts -- read_text() with text mode translates
    # newlines on Windows, so str length != on-disk bytes.
    after_size = path.stat().st_size
    assert data["total_size"] == after_size
    assert after_size == before_size + data["bytes_appended"], (
        f"on-disk delta {after_size - before_size} != "
        f"reported {data['bytes_appended']}"
    )
    after_text = path.read_text(encoding="utf-8")
    assert content in after_text
    assert "verifier_tag_abc" in after_text
    # Tag-defaulting: when tag is omitted, ctx.run_id should be used.
    result_str2 = await write_memory_handler(
        {"kind": "procedural",
         "content": "Second entry with default tag."},
        ctx,
    )
    data2 = json.loads(result_str2)
    final_text = path.read_text(encoding="utf-8")
    assert "mem_test_write" in final_text, "default tag should be ctx.run_id"
    print(f"  default-tag entry also appended (size now {data2['total_size']})")


async def test_write_memory_rejects_unsupported() -> None:
    print("\n--- Test 6: write_memory rejects kind='episodic' / 'semantic' ---")
    ctx = HostContext(run_id="mem_test_reject")
    for bad_kind in ("episodic", "semantic", "junk"):
        result_str = await write_memory_handler(
            {"kind": bad_kind, "content": "should not be written"}, ctx
        )
        data = json.loads(result_str)
        assert "error" in data, f"should reject kind={bad_kind!r}"
    print("  episodic / semantic / junk all rejected cleanly")
    # Also reject empty content.
    result_str = await write_memory_handler(
        {"kind": "procedural", "content": "  "}, ctx
    )
    assert "error" in json.loads(result_str)
    print("  empty content rejected")


async def main() -> int:
    print(f"Memory verifier using CCO_MEMORY_DIR={_TMPDIR}")
    try:
        await _seed_two_episodic_runs()
        await test_procedural_all()
        await test_procedural_filter()
        await test_episodic_empty()
        await test_episodic_populated()
        await test_episodic_missing_vessel_id()
        await test_semantic_stub()
        await test_write_memory_appends()
        await test_write_memory_rejects_unsupported()
    finally:
        await _cleanup_runs()
        await dispose_engine()
        # Tear down temp dir.
        shutil.rmtree(_TMPDIR, ignore_errors=True)
    print("\nALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
