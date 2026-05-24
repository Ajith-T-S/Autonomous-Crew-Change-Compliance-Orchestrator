"""The Master Orchestrator's run loop.

Parallel in shape to specialists/runner.run_specialist, but:
    - tools are HOST tools (Python functions), not MCP servers
    - the dispatch table is HOST_TOOL_HANDLERS, not MCPBridge
    - each tool gets a HostContext containing the run_id

Specialist invocations happen WITHIN this loop, through the
spawn_subagent host tool, which calls run_specialist internally.
"""

from __future__ import annotations

import json
from typing import Any

import anthropic
from pydantic import BaseModel

from app.logging_config import get_logger
from app.orchestrator.definition import OrchestratorDefinition
from app.orchestrator.host_tools import (
    HOST_TOOL_HANDLERS,
    HostContext,
)
from app.orchestrator.schemas import OrchestratorBrief
from app.settings import get_settings
from app.specialists.runner import (
    BudgetExceededError,
    ResultSchemaError,
    RunStats,
    SpecialistError,
    estimate_cost_usd,
    parse_final,
    _final_text,
)

log = get_logger("orchestrator.runner")


class OrchestratorError(Exception):
    """Base class for orchestrator-runner failures."""


async def run_orchestrator(
    spec: OrchestratorDefinition,
    brief: OrchestratorBrief,
) -> tuple[BaseModel, RunStats]:
    """Drive the orchestrator to completion.

    Returns (typed OrchestratorResult, RunStats).
    Raises BudgetExceededError on step/$ overrun,
           ResultSchemaError on unparseable final answer,
           OrchestratorError on other unrecoverable conditions.
    """
    if not isinstance(brief, spec.brief_schema):
        raise OrchestratorError(
            f"brief is {type(brief).__name__}, "
            f"expected {spec.brief_schema.__name__}"
        )

    settings = get_settings()
    if not settings.anthropic_api_key:
        raise OrchestratorError(
            "ANTHROPIC_API_KEY is empty -- the orchestrator needs a live "
            "API key. Set it in .env."
        )

    from app.orchestrator.checkpoint import (  # local imports: avoid cycles
        load_checkpoint, mark_resumed, save_checkpoint,
    )
    from app.telemetry import get_tracer
    tracer = get_tracer()

    client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
    ctx = HostContext(run_id=brief.run_id)

    tools = spec.host_tool_schemas

    with tracer.start_as_current_span(
        "orchestrator.run",
        attributes={
            "cco.run_id": brief.run_id,
            "cco.model": spec.model,
            "cco.max_steps": spec.max_steps,
            "cco.max_budget_usd": spec.max_budget_usd,
            "cco.trigger.type": brief.trigger.type,
            "cco.trigger.vessel": brief.trigger.vessel.id,
            "cco.trigger.rank": brief.trigger.rank,
            "cco.trigger.port": brief.trigger.embark.port_code,
        },
    ) as outer_span:
        # ---- crash-recovery: load checkpoint if this is a resume ----
        checkpoint = await load_checkpoint(brief.run_id)
        if checkpoint is not None:
            messages: list[dict[str, Any]] = checkpoint.messages
            in_tokens = checkpoint.in_tokens
            out_tokens = checkpoint.out_tokens
            start_step = checkpoint.step + 1
            resumed_count = await mark_resumed(brief.run_id)
            outer_span.set_attribute("cco.resumed", True)
            outer_span.set_attribute("cco.resumed_from_step", checkpoint.step)
            outer_span.set_attribute("cco.resumed_count", resumed_count)
            log.info(
                "orchestrator_resumed",
                run_id=brief.run_id,
                from_step=start_step,
                in_tokens=in_tokens,
                out_tokens=out_tokens,
                resumed_count=resumed_count,
            )
        else:
            # ---- fresh start: compose initial user message ----
            result_schema = spec.result_schema.model_json_schema()
            user_msg = (
                f"Brief payload:\n{brief.model_dump_json(indent=2)}\n\n"
                "When your run is complete (publish_plan succeeded AND the final "
                "audit entry is written), respond with a single JSON object that "
                "validates against the schema below. Do NOT wrap it in markdown "
                "fences. Do NOT add prose around it.\n\n"
                f"Result schema:\n{json.dumps(result_schema, indent=2)}"
            )
            messages = [{"role": "user", "content": user_msg}]
            in_tokens = 0
            out_tokens = 0
            start_step = 1

        for step in range(start_step, spec.max_steps + 1):
            log.info(
                "orchestrator_step",
                run_id=brief.run_id,
                step=step,
                model=spec.model,
            )
            with tracer.start_as_current_span(
                "orchestrator.step",
                attributes={
                    "cco.run_id": brief.run_id,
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
                "orchestrator_response",
                run_id=brief.run_id,
                step=step,
                stop_reason=response.stop_reason,
                input_tokens=response.usage.input_tokens,
                output_tokens=response.usage.output_tokens,
                spend_usd_cumulative=spend,
            )

            if spend > spec.max_budget_usd:
                outer_span.set_attribute("cco.outcome", "budget_exceeded")
                raise BudgetExceededError(
                    f"orchestrator exceeded ${spec.max_budget_usd:.2f}: "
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
                    handler = HOST_TOOL_HANDLERS.get(block.name)
                    if handler is None:
                        log.error(
                            "unknown_host_tool",
                            tool=block.name,
                            run_id=brief.run_id,
                        )
                        tool_results.append({
                            "type": "tool_result",
                            "tool_use_id": block.id,
                            "content": json.dumps({
                                "error": f"unknown host tool: {block.name!r}",
                            }),
                            "is_error": True,
                        })
                        continue
                    # Wrap each host-tool call so the trace shows which
                    # spawn_subagent / publish_plan / write_audit fired
                    # and how long it took. The handler's own internal
                    # spans (e.g. specialist.compliance.run) appear as
                    # children of this span automatically.
                    with tracer.start_as_current_span(
                        f"orchestrator.host_tool.{block.name}",
                        attributes={
                            "cco.run_id": brief.run_id,
                            "cco.host_tool": block.name,
                        },
                    ) as ht_span:
                        try:
                            result_str = await handler(block.input, ctx)
                            ht_span.set_attribute("cco.host_tool.outcome", "ok")
                            tool_results.append({
                                "type": "tool_result",
                                "tool_use_id": block.id,
                                "content": result_str,
                            })
                        except (BudgetExceededError, ResultSchemaError,
                                SpecialistError) as exc:
                            ht_span.set_attribute("cco.host_tool.outcome",
                                                  "specialist_error")
                            log.error(
                                "host_tool_specialist_error",
                                tool=block.name,
                                error=str(exc),
                                run_id=brief.run_id,
                            )
                            tool_results.append({
                                "type": "tool_result",
                                "tool_use_id": block.id,
                                "content": json.dumps({"error": str(exc)}),
                                "is_error": True,
                            })
                        except Exception as exc:  # noqa: BLE001
                            ht_span.set_attribute("cco.host_tool.outcome", "error")
                            log.error(
                                "host_tool_failed",
                                tool=block.name,
                                error=str(exc),
                                run_id=brief.run_id,
                            )
                            tool_results.append({
                                "type": "tool_result",
                                "tool_use_id": block.id,
                                "content": json.dumps({"error": str(exc)}),
                                "is_error": True,
                            })
                messages.append({"role": "assistant", "content": response.content})
                messages.append({"role": "user", "content": tool_results})
                # Checkpoint after the user-side tool_results have been
                # appended. If we crash mid-step (e.g. inside a host tool
                # handler), the next resume re-runs that step; idempotency
                # keys on side-effecting tools keep that safe.
                await save_checkpoint(
                    brief.run_id,
                    messages=messages,
                    step=step,
                    in_tokens=in_tokens,
                    out_tokens=out_tokens,
                )
                continue

            raise OrchestratorError(
                f"unexpected stop_reason: {response.stop_reason!r}"
            )

        outer_span.set_attribute("cco.outcome", "max_steps_exceeded")
        raise BudgetExceededError(
            f"orchestrator exceeded max_steps={spec.max_steps}"
        )
