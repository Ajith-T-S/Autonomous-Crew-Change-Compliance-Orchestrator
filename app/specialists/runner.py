"""Specialist runner -- drives any SpecialistDefinition against the
Anthropic API + our MCP tool servers.

Loop shape (standard Anthropic tool-use):

    while not done and budget ok:
        response = client.messages.create(..., tools=mcp_tools, ...)
        if response.stop_reason == 'end_turn':
            parse final JSON, validate against result_schema, return
        if response.stop_reason == 'tool_use':
            forward each tool_use block to the MCP server,
            append tool_result blocks, continue
        else: raise

Budget enforcement is best-effort: we estimate USD spend after each
response from input/output token counts and the model's price card.
Hard step cap is also enforced. Either trip aborts the run cleanly.
"""

from __future__ import annotations

import json
from contextlib import AsyncExitStack
from dataclasses import dataclass
from typing import Any, Type

import anthropic
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from pydantic import BaseModel, ValidationError

from app.logging_config import get_logger
from app.settings import get_settings
from app.specialists.definition import SpecialistDefinition
from app.specialists.mcp_registry import MCP_SERVERS, McpServerSpec

log = get_logger("app.specialists.runner")


# ---------------------------------------------------------------------------
# Pricing card. Approximate; update as Anthropic publishes new tiers.
# Values are USD per 1M tokens (input, output).
# ---------------------------------------------------------------------------
_PRICING: dict[str, tuple[float, float]] = {
    # Demo's design-time names (per CLAUDE.md models)
    "claude-opus-4-7":    (15.00, 75.00),
    "claude-sonnet-4-6":  (3.00, 15.00),
    "claude-haiku-4-5":   (0.80, 4.00),
    # Current-gen aliases a developer might point at via env
    "claude-opus-4-1-20250805":     (15.00, 75.00),
    "claude-sonnet-4-5-20250929":   (3.00, 15.00),
    "claude-sonnet-4-5":            (3.00, 15.00),
    "claude-haiku-3-5":             (0.80, 4.00),
}

# Conservative fallback when model id is not in _PRICING -- treat as Sonnet+50%.
_DEFAULT_PRICING = (4.50, 22.50)


def estimate_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    in_p, out_p = _PRICING.get(model, _DEFAULT_PRICING)
    return (input_tokens * in_p + output_tokens * out_p) / 1_000_000


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------

class SpecialistError(Exception):
    """Base class for specialist-runner failures."""


class BudgetExceededError(SpecialistError):
    """Raised when a specialist exceeds its step or USD budget."""


class ResultSchemaError(SpecialistError):
    """Raised when the model's final answer doesn't parse to result_schema."""


# ---------------------------------------------------------------------------
# MCP bridge -- Anthropic tool_use <-> our stdio MCP servers
# ---------------------------------------------------------------------------

class MCPBridge:
    """Opens one stdio session per server, routes tool calls by tool name."""

    def __init__(self) -> None:
        self._stack = AsyncExitStack()
        self._sessions: dict[str, ClientSession] = {}
        self._tool_to_server: dict[str, str] = {}
        self._tool_schemas: dict[str, dict[str, Any]] = {}

    async def open(self, server_specs: list[McpServerSpec]) -> None:
        """Spawn each server and enumerate its tools."""
        for s in server_specs:
            params = StdioServerParameters(command=s.command, args=list(s.args))
            read, write = await self._stack.enter_async_context(stdio_client(params))
            session = ClientSession(read, write)
            await self._stack.enter_async_context(session)
            await session.initialize()
            self._sessions[s.name] = session

            tools = await session.list_tools()
            for t in tools.tools:
                self._tool_to_server[t.name] = s.name
                self._tool_schemas[t.name] = {
                    "name": t.name,
                    "description": t.description or "",
                    "input_schema": t.inputSchema,
                }
            log.info(
                "mcp_server_opened",
                server=s.name,
                tools=[t.name for t in tools.tools],
            )

    async def close(self) -> None:
        await self._stack.aclose()

    def anthropic_tools(self, allowed: tuple[str, ...] | None = None) -> list[dict[str, Any]]:
        """Return tool schemas in the shape Anthropic's API expects."""
        if allowed is None:
            return list(self._tool_schemas.values())
        out = []
        for name in allowed:
            if name not in self._tool_schemas:
                raise SpecialistError(
                    f"allowed_tool {name!r} not exposed by any open MCP server "
                    f"(available: {sorted(self._tool_schemas)})"
                )
            out.append(self._tool_schemas[name])
        return out

    async def call(self, tool_name: str, args: dict[str, Any]) -> str:
        """Forward a tool_use to the right MCP server, return a JSON string."""
        from app.telemetry import get_tracer  # local import: avoid cycles
        tracer = get_tracer()
        with tracer.start_as_current_span(
            f"mcp.tool.{tool_name}",
            attributes={
                "cco.tool.name": tool_name,
                "cco.tool.server": self._tool_to_server.get(tool_name, "?"),
            },
        ) as span:
            server_name = self._tool_to_server.get(tool_name)
            if server_name is None:
                span.set_attribute("cco.tool.outcome", "unknown_tool")
                return json.dumps({"error": f"unknown tool {tool_name!r}"})
            session = self._sessions[server_name]
            result = await session.call_tool(tool_name, args)
            if result.isError:
                span.set_attribute("cco.tool.outcome", "error")
                text = "".join(
                    getattr(c, "text", "") for c in (result.content or [])
                )
                return json.dumps({"error": text or "tool call failed"})
            span.set_attribute("cco.tool.outcome", "ok")
            if result.structuredContent is not None:
                return json.dumps(result.structuredContent)
            return "".join(getattr(c, "text", "") for c in (result.content or []))


# ---------------------------------------------------------------------------
# Result schema instructions + parsing
# ---------------------------------------------------------------------------

def render_brief(brief: BaseModel) -> str:
    """User message that hands the brief + the required output shape."""
    schema_json = json.dumps(
        brief.__class__.model_json_schema(), indent=2
    )
    brief_json = brief.model_dump_json(indent=2)
    return (
        "Brief (matches this schema):\n"
        f"{schema_json}\n\n"
        "Brief payload:\n"
        f"{brief_json}\n\n"
        "When you have completed your analysis, reply with a single JSON "
        "object that validates against the result schema below. Do NOT "
        "wrap it in markdown fences. Do NOT add prose around it.\n\n"
        "Result schema:\n"
        f"{json.dumps(_simplified_schema_for_prompt(brief), indent=2)}"
    )


def _simplified_schema_for_prompt(_brief: BaseModel) -> dict[str, Any]:
    """Placeholder -- the caller injects the actual result_schema via
    `runner.run_specialist`. We keep this function so the prompt can be
    constructed even in dry-run mode without a result schema yet."""
    return {}


def _final_text(response: Any) -> str:
    parts = [b.text for b in response.content if getattr(b, "type", None) == "text"]
    return "".join(parts).strip()


def _strip_fence(text: str) -> str:
    """Tolerate the model occasionally adding ```json ... ```."""
    text = text.strip()
    if text.startswith("```"):
        # Drop the first fence line; drop trailing fence if present.
        lines = text.split("\n")
        if lines[-1].strip().startswith("```"):
            lines = lines[1:-1]
        else:
            lines = lines[1:]
        text = "\n".join(lines).strip()
    return text


def _extract_json_object(text: str) -> str:
    """Find the largest balanced top-level JSON object in `text`.

    Models occasionally surround their answer with prose despite the
    prompt asking them not to. This walks the string, finds every '{'
    that opens at depth 0, and returns the longest balanced object.
    """
    candidates: list[str] = []
    depth = 0
    start = -1
    in_string = False
    escape = False
    for i, ch in enumerate(text):
        if in_string:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and start != -1:
                candidates.append(text[start:i + 1])
                start = -1
    if not candidates:
        return text  # fall through to a clean validation error
    # Prefer the longest -- the model's "final answer" tends to be
    # bigger than any incidental {} it might mention earlier.
    return max(candidates, key=len)


def parse_final(text: str, schema_class: Type[BaseModel]) -> BaseModel:
    body = _strip_fence(text)
    # First try the whole body verbatim (the happy path -- the model
    # followed instructions and emitted just JSON).
    try:
        return schema_class.model_validate_json(body)
    except ValidationError:
        pass
    # Fallback: extract the largest balanced JSON object from any prose.
    extracted = _extract_json_object(body)
    try:
        return schema_class.model_validate_json(extracted)
    except ValidationError as exc:
        raise ResultSchemaError(
            f"final answer did not match {schema_class.__name__}: "
            f"{exc.error_count()} validation error(s)\n\nText:\n{body}"
        ) from exc


# ---------------------------------------------------------------------------
# Run stats
# ---------------------------------------------------------------------------

@dataclass
class RunStats:
    steps: int
    input_tokens: int
    output_tokens: int
    spend_usd: float


# ---------------------------------------------------------------------------
# The runner
# ---------------------------------------------------------------------------

async def run_specialist(
    spec: SpecialistDefinition,
    brief: BaseModel,
) -> tuple[BaseModel, RunStats]:
    """Drive a specialist to completion. Returns (typed_result, stats).

    Raises SpecialistError subclasses on budget overrun or unparseable
    final answer.
    """
    from app.telemetry import get_tracer  # local import: avoid module cycles
    tracer = get_tracer()

    if not isinstance(brief, spec.brief_schema):
        raise SpecialistError(
            f"brief is {type(brief).__name__}, "
            f"expected {spec.brief_schema.__name__}"
        )

    settings = get_settings()
    if not settings.anthropic_api_key:
        raise SpecialistError(
            "ANTHROPIC_API_KEY is empty -- the specialist needs a live API key. "
            "Set it in .env."
        )

    client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)

    # Pull run_id from the brief if it has one; otherwise empty string. Used
    # only for trace attribution -- never sent on the wire.
    run_id_attr = str(getattr(brief, "run_id", "") or "")

    with tracer.start_as_current_span(
        f"specialist.{spec.name}.run",
        attributes={
            "cco.run_id": run_id_attr,
            "cco.specialist": spec.name,
            "cco.model": spec.model,
            "cco.max_steps": spec.max_steps,
            "cco.max_budget_usd": spec.max_budget_usd,
        },
    ) as outer_span:
        bridge = MCPBridge()
        try:
            await bridge.open([MCP_SERVERS[name] for name in spec.mcp_servers])
            tools = bridge.anthropic_tools(allowed=spec.allowed_tools)

            # Compose the user message: brief + the required result schema.
            result_schema = spec.result_schema.model_json_schema()
            user_msg = (
                f"Brief payload:\n{brief.model_dump_json(indent=2)}\n\n"
                "When you have completed your analysis, respond with a single "
                "JSON object that validates against the schema below. Do NOT "
                "wrap it in markdown fences. Do NOT add prose around it.\n\n"
                f"Result schema:\n{json.dumps(result_schema, indent=2)}"
            )

            messages: list[dict[str, Any]] = [
                {"role": "user", "content": user_msg}
            ]
            in_tokens = 0
            out_tokens = 0

            for step in range(1, spec.max_steps + 1):
                log.info(
                    "specialist_step",
                    specialist=spec.name,
                    step=step,
                    model=spec.model,
                )
                with tracer.start_as_current_span(
                    f"specialist.{spec.name}.step",
                    attributes={
                        "cco.run_id": run_id_attr,
                        "cco.specialist": spec.name,
                        "cco.step": step,
                        "cco.model": spec.model,
                    },
                ) as step_span:
                    response = await client.messages.create(
                        model=spec.model,
                        system=spec.system_prompt,
                        tools=tools,
                        messages=messages,
                        max_tokens=4096,
                    )
                    in_tokens += response.usage.input_tokens
                    out_tokens += response.usage.output_tokens
                    spend = estimate_cost_usd(spec.model, in_tokens, out_tokens)

                    step_span.set_attribute("cco.input_tokens", response.usage.input_tokens)
                    step_span.set_attribute("cco.output_tokens", response.usage.output_tokens)
                    step_span.set_attribute("cco.spend_usd_cumulative", float(spend))
                    step_span.set_attribute("cco.stop_reason", response.stop_reason or "")

                log.info(
                    "specialist_response",
                    specialist=spec.name,
                    step=step,
                    stop_reason=response.stop_reason,
                    input_tokens=response.usage.input_tokens,
                    output_tokens=response.usage.output_tokens,
                    spend_usd_cumulative=spend,
                )

                if spend > spec.max_budget_usd:
                    outer_span.set_attribute("cco.outcome", "budget_exceeded")
                    raise BudgetExceededError(
                        f"{spec.name} exceeded ${spec.max_budget_usd:.2f}: "
                        f"actual ${spend:.4f} after step {step}"
                    )

                if response.stop_reason == "end_turn":
                    final = parse_final(_final_text(response), spec.result_schema)
                    outer_span.set_attribute("cco.outcome", "ok")
                    outer_span.set_attribute("cco.steps", step)
                    outer_span.set_attribute("cco.input_tokens_total", in_tokens)
                    outer_span.set_attribute("cco.output_tokens_total", out_tokens)
                    outer_span.set_attribute("cco.spend_usd", float(spend))
                    return final, RunStats(
                        steps=step,
                        input_tokens=in_tokens,
                        output_tokens=out_tokens,
                        spend_usd=spend,
                    )

                if response.stop_reason == "tool_use":
                    tool_results = []
                    for block in response.content:
                        if getattr(block, "type", None) != "tool_use":
                            continue
                        try:
                            result_str = await bridge.call(block.name, block.input)
                            tool_results.append({
                                "type": "tool_result",
                                "tool_use_id": block.id,
                                "content": result_str,
                            })
                        except Exception as exc:  # noqa: BLE001
                            log.error(
                                "tool_call_failed",
                                tool=block.name,
                                error=str(exc),
                            )
                            tool_results.append({
                                "type": "tool_result",
                                "tool_use_id": block.id,
                                "content": json.dumps({"error": str(exc)}),
                                "is_error": True,
                            })
                    # Anthropic API expects the assistant's content list back
                    # verbatim, then a user message with tool_result blocks.
                    messages.append({"role": "assistant", "content": response.content})
                    messages.append({"role": "user", "content": tool_results})
                    continue

                raise SpecialistError(
                    f"unexpected stop_reason: {response.stop_reason!r}"
                )

            outer_span.set_attribute("cco.outcome", "max_steps_exceeded")
            raise BudgetExceededError(
                f"{spec.name} exceeded max_steps={spec.max_steps}"
            )
        finally:
            await bridge.close()
