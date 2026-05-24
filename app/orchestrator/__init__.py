"""Master Orchestrator agent.

Conducts the run end-to-end:
    trigger -> draft plan -> spawn specialists -> assemble plan ->
    publish_plan (HITL-gated when wired) -> write audit -> done.

Per design.md sec 5.1, the orchestrator NEVER touches operational tools
directly. Its only tools are host-level: spawn_subagent, write_audit,
publish_plan, (and later) read_memory + write_memory.
"""
