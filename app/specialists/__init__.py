"""Specialist subagents for the Crew Change & Compliance Orchestrator.

Each specialist is a SpecialistDefinition + a system-prompt markdown file
+ optional brief/result schemas. The runner (`runner.run_specialist`)
drives any spec end-to-end via the bare anthropic SDK and our existing
MCP tool servers.
"""
