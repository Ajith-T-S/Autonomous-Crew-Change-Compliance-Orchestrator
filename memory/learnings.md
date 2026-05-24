# Learnings

This file is **appended** to by the Master Orchestrator at the end of
every run via `write_memory(kind="procedural", content=..., tag=run_id)`.
Each entry is a single short observation -- typically one or two
sentences -- captured because it would have been useful at planning time.

The orchestrator reads this file at the start of every run as part of
its procedural-memory load. Recent entries influence future plans.

(no entries yet)
