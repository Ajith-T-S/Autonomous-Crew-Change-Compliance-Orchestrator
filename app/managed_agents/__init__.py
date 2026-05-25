"""Managed Agents migration code (Phase 1.5+).

Replaces app/specialists/runner.py and app/orchestrator/runner.py.
Tools execute via a self-hosted EnvironmentWorker so our local Postgres,
mail, etc. stay on this machine while Anthropic runs the agent loop.
"""
