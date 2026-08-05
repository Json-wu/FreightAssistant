from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any, TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, StateGraph

from schemas.logistics import ChatTurn, LogisticsIntent, LogisticsQuoteResponse
from schemas.policy import PolicyComplianceItem
from schemas.thinking import ThinkingStep, step_timer
from services.agent_tools import AgentTools
from services.remote_area_check import RemoteAreaStatus
from utils.incremental_intent import try_incremental_intent_update
from utils.intent_defaults import build_combined_user_text

StepCallback = Callable[[ThinkingStep, list[ThinkingStep]], Awaitable[None]]


class QuoteGraphState(TypedDict, total=False):
    user_message: str
    history: list[ChatTurn]
    previous_intent: LogisticsIntent | None
    intent: LogisticsIntent | None
    thinking_steps: list[ThinkingStep]
    policy_items: list[PolicyComplianceItem]
    remote_status: RemoteAreaStatus | None
    skip_llm_extract: bool
    response: LogisticsQuoteResponse | None


def _get_step_callback(config: RunnableConfig) -> StepCallback | None:
    configurable = config.get("configurable") or {}
    callback = configurable.get("step_callback")
    return callback if callable(callback) else None


def build_quote_langgraph(tools: AgentTools) -> Any:
    async def _append_step(
        state: QuoteGraphState,
        step: ThinkingStep,
        config: RunnableConfig,
    ) -> list[ThinkingStep]:
        steps = list(state.get("thinking_steps") or [])
        steps.append(step)
        callback = _get_step_callback(config)
        if callback is not None:
            await callback(step, steps)
        return steps

    async def detect_incremental_node(
        state: QuoteGraphState,
        config: RunnableConfig,
    ) -> dict[str, Any]:
        previous_intent = state.get("previous_intent")
        user_message = state.get("user_message", "")
        updated, change_desc = try_incremental_intent_update(user_message, previous_intent)
        if updated is None:
            return {"skip_llm_extract": False}

        t0 = step_timer()
        step = ThinkingStep(
            step=1,
            title="增量意图更新",
            summary=f"跳过 LLM，{change_desc}",
            detail=updated.model_dump(mode="json"),
            duration_ms=round((step_timer() - t0) * 1000, 1),
        )
        steps = await _append_step(state, step, config)
        return {
            "intent": updated,
            "thinking_steps": steps,
            "skip_llm_extract": True,
        }

    async def extract_intent_node(
        state: QuoteGraphState,
        config: RunnableConfig,
    ) -> dict[str, Any]:
        callback = _get_step_callback(config)

        async def extract_callback(step: ThinkingStep, all_steps: list[ThinkingStep]) -> None:
            if callback is not None:
                await callback(step, all_steps)

        intent, extract_steps = await tools.extract_logistics_intent(
            state.get("user_message", ""),
            history=state.get("history"),
            previous_intent=state.get("previous_intent"),
            step_callback=extract_callback,
        )
        return {
            "intent": intent,
            "thinking_steps": extract_steps,
            "skip_llm_extract": False,
        }

    async def check_policies_node(
        state: QuoteGraphState,
        config: RunnableConfig,
    ) -> dict[str, Any]:
        intent = state.get("intent")
        if intent is None:
            return {}

        policy_items = tools.check_policy_compliance(intent)
        step = ThinkingStep(
            step=6,
            title="政策合规检查",
            summary=f"命中 {len(policy_items)} 条政策提示",
            detail={"items": [item.model_dump() for item in policy_items]},
        )
        steps = await _append_step(state, step, config)
        return {"policy_items": policy_items, "thinking_steps": steps}

    async def resolve_postal_node(
        state: QuoteGraphState,
        config: RunnableConfig,
    ) -> dict[str, Any]:
        intent = state.get("intent")
        if intent is None:
            return {}

        context_text = build_combined_user_text(
            [turn for turn in (state.get("history") or []) if turn.role == "user"],
            state.get("user_message", ""),
        )
        postal_step = await tools.resolve_postal_with_trace(intent, context_text)
        steps = await _append_step(state, postal_step, config)
        return {"thinking_steps": steps}

    async def check_remote_node(
        state: QuoteGraphState,
        config: RunnableConfig,
    ) -> dict[str, Any]:
        intent = state.get("intent")
        if intent is None:
            return {}

        remote_status, remote_step = await tools.check_remote_area_with_trace(intent)
        steps = await _append_step(state, remote_step, config)
        return {"remote_status": remote_status, "thinking_steps": steps}

    async def finalize_node(
        state: QuoteGraphState,
        config: RunnableConfig,
    ) -> dict[str, Any]:
        from services.quote_graph import _finalize_quote_node

        result = await _finalize_quote_node(dict(state), tools)
        return {"response": result, "thinking_steps": result.thinking_steps}

    def _route_after_detect(state: QuoteGraphState) -> str:
        if state.get("skip_llm_extract"):
            return "check_policies"
        return "extract_intent"

    graph = StateGraph(QuoteGraphState)
    graph.add_node("detect_incremental", detect_incremental_node)
    graph.add_node("extract_intent", extract_intent_node)
    graph.add_node("check_policies", check_policies_node)
    graph.add_node("resolve_postal", resolve_postal_node)
    graph.add_node("check_remote", check_remote_node)
    graph.add_node("finalize", finalize_node)

    graph.set_entry_point("detect_incremental")
    graph.add_conditional_edges(
        "detect_incremental",
        _route_after_detect,
        {
            "extract_intent": "extract_intent",
            "check_policies": "check_policies",
        },
    )
    graph.add_edge("extract_intent", "check_policies")
    graph.add_edge("check_policies", "resolve_postal")
    graph.add_edge("resolve_postal", "check_remote")
    graph.add_edge("check_remote", "finalize")
    graph.add_edge("finalize", END)
    return graph.compile()
