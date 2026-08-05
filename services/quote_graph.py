from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

from langchain_core.runnables import RunnableConfig

from schemas.logistics import (
    ChatTurn,
    LogisticsIntent,
    LogisticsQuoteResponse,
    QuoteApiResponse,
    ShippingRateOption,
)
from schemas.policy import PolicyComplianceItem, QuotePreview, QuotePreviewLine
from schemas.quote_stream import QuoteStreamEvent
from schemas.thinking import ThinkingStep, step_timer
from services.agent_tools import AgentTools
from services.remote_area_check import RemoteAreaStatus
from utils.config import get_settings
from utils.formatter import build_quote_message_bundle
from utils.quote_selector import build_presentation_quotes
from utils.tracing import record_thinking_steps, traceable_step

_NODE_PROGRESS: dict[str, str] = {
    "detect_incremental": "正在分析物流参数…",
    "extract_intent": "正在分析物流参数…",
    "check_policies": "正在校验运输政策…",
    "resolve_postal": "正在推断邮编与偏远分区…",
    "check_remote": "正在推断邮编与偏远分区…",
    "finalize": "正在匹配价目表并计算费用…",
}


def _transport_label(primary: ShippingRateOption) -> str:
    if primary.transport == "sea":
        return "海派"
    if primary.service_level == "加急" or (primary.cargo_code or "").startswith("KDDU"):
        return "空运快递"
    return "空运"


def build_quote_preview(
    intent: LogisticsIntent,
    primary: ShippingRateOption,
    policy_items: list[PolicyComplianceItem],
) -> QuotePreview:
    lines: list[QuotePreviewLine] = [
        QuotePreviewLine(label="主运费", amount=primary.main_fee, unit=primary.price_unit),
    ]
    if primary.delivery_fee:
        lines.append(
            QuotePreviewLine(label="派送费", amount=primary.delivery_fee, unit="RMB")
        )
    if primary.oversize_fee:
        lines.append(
            QuotePreviewLine(label="超大件费", amount=primary.oversize_fee, unit="RMB/件")
        )

    breakdown = primary.breakdown
    return QuotePreview(
        route=f"{intent.origin or '?'} → {intent.destination or '?'}",
        cargo_name=intent.cargo_name or "未知品名",
        cargo_code=primary.cargo_code or "",
        transport_label=_transport_label(primary),
        chargeable_weight_kg=primary.chargeable_weight_kg,
        chargeable_cbm=primary.chargeable_cbm,
        lines=lines,
        total_fee=primary.total_fee,
        currency=primary.currency,
        policy_warnings=[
            item.message for item in policy_items if item.level in {"warning", "block"}
        ],
        eta_hint=primary.eta_hint or (breakdown.eta_hint if breakdown else None),
    )


def _quote_to_api_response(result: LogisticsQuoteResponse) -> QuoteApiResponse:
    return QuoteApiResponse(
        success=result.status == "complete",
        intent=result.intent,
        quote=result.quote,
        quote_options=result.quote_options,
        message=result.message,
        quote_intro=result.quote_intro,
        quote_footer=result.quote_footer,
        quote_option_messages=result.quote_option_messages,
        thinking_steps=result.thinking_steps,
        policy_items=result.policy_items,
        quote_preview=result.quote_preview,
    )


async def _finalize_quote_node(
    state: dict[str, object],
    tools: AgentTools,
) -> LogisticsQuoteResponse:
    intent = state["intent"]
    assert isinstance(intent, LogisticsIntent)
    steps = list(state.get("thinking_steps") or [])
    assert all(isinstance(item, ThinkingStep) for item in steps)
    policy_items = state.get("policy_items") or []
    assert all(isinstance(item, PolicyComplianceItem) for item in policy_items)
    remote_status = state.get("remote_status")

    if not tools.is_complete(intent):
        message, follow_step = await tools.generate_follow_up(intent)
        steps.append(follow_step)
        record_thinking_steps(steps)
        return LogisticsQuoteResponse(
            status="incomplete",
            intent=intent,
            quote=None,
            quote_options=[],
            message=message,
            thinking_steps=steps,
            policy_items=list(policy_items),
        )

    t0 = step_timer()
    all_options = await tools.calculate_shipping_rates(
        intent,
        remote_status=remote_status if isinstance(remote_status, RemoteAreaStatus) else None,
    )
    steps.append(
        ThinkingStep(
            step=8,
            title="价目表计费引擎",
            summary=f"匹配 {len(all_options)} 条可用方案",
            detail={"total_candidates": len(all_options)},
            duration_ms=round((step_timer() - t0) * 1000, 1),
        )
    )

    primary, quote_options = build_presentation_quotes(
        all_options,
        intent.shipping_method_preference,
        needs_delivery=intent.needs_delivery,
        priority=intent.priority,
    )
    bundle = build_quote_message_bundle(intent, primary, quote_options)
    preview = build_quote_preview(intent, primary, list(policy_items))

    if policy_items:
        warnings = [
            item.message
            for item in policy_items
            if isinstance(item, PolicyComplianceItem) and item.level == "warning"
        ]
        if warnings:
            bundle_message = bundle.message + "\n\n⚠️ 政策提示：\n" + "\n".join(f"· {w}" for w in warnings[:3])
        else:
            bundle_message = bundle.message
    else:
        bundle_message = bundle.message

    steps.append(
        ThinkingStep(
            step=10,
            title="生成报价话术",
            summary="已输出推荐方案及运单预览",
            detail={"preview_total": preview.total_fee},
        )
    )
    record_thinking_steps(steps)

    return LogisticsQuoteResponse(
        status="complete",
        intent=intent,
        quote=primary,
        quote_options=quote_options,
        message=bundle_message,
        quote_intro=bundle.intro,
        quote_footer=bundle.footer,
        quote_option_messages=bundle.options,
        thinking_steps=steps,
        policy_items=list(policy_items),
        quote_preview=preview,
    )


async def stream_quote_graph(
    tools: AgentTools,
    *,
    user_message: str,
    history: list[ChatTurn] | None = None,
    previous_intent: LogisticsIntent | None = None,
) -> AsyncIterator[QuoteStreamEvent]:
    """流式执行询价图，每完成一步即推送 SSE 事件。"""
    if get_settings().use_langgraph:
        async for event in _stream_langgraph_quote(
            tools,
            user_message=user_message,
            history=history,
            previous_intent=previous_intent,
        ):
            yield event
        return

    async for event in _stream_linear_quote(
        tools,
        user_message=user_message,
        history=history,
        previous_intent=previous_intent,
    ):
        yield event


async def _stream_langgraph_quote(
    tools: AgentTools,
    *,
    user_message: str,
    history: list[ChatTurn] | None = None,
    previous_intent: LogisticsIntent | None = None,
) -> AsyncIterator[QuoteStreamEvent]:
    from services.langgraph_quote import QuoteGraphState, build_quote_langgraph

    queue: asyncio.Queue[QuoteStreamEvent | None] = asyncio.Queue()
    steps: list[ThinkingStep] = []
    graph = build_quote_langgraph(tools)

    async def push_step(step: ThinkingStep, all_steps: list[ThinkingStep]) -> None:
        await queue.put(
            QuoteStreamEvent(
                event="step",
                step=step,
                thinking_steps=list(all_steps),
            )
        )

    async def step_callback(step: ThinkingStep, all_steps: list[ThinkingStep]) -> None:
        nonlocal steps
        steps = list(all_steps)
        await push_step(step, all_steps)

    async def worker() -> None:
        nonlocal steps
        try:
            initial: QuoteGraphState = {
                "user_message": user_message,
                "history": history or [],
                "previous_intent": previous_intent,
                "policy_items": [],
                "thinking_steps": [],
            }
            config: RunnableConfig = {"configurable": {"step_callback": step_callback}}
            result: LogisticsQuoteResponse | None = None
            seen_nodes: set[str] = set()

            async for update in graph.astream(initial, config=config, stream_mode="updates"):
                for node_name in update:
                    if node_name not in seen_nodes:
                        seen_nodes.add(node_name)
                        message = _NODE_PROGRESS.get(node_name)
                        if message:
                            await queue.put(QuoteStreamEvent(event="progress", message=message))
                    patch = update[node_name]
                    if patch.get("response") is not None:
                        result = patch["response"]

            if result is None:
                final_state = await graph.ainvoke(initial, config=config)
                result = final_state.get("response")

            if result is None:
                raise RuntimeError("LangGraph 未生成响应")

            for step in result.thinking_steps[len(steps) :]:
                steps.append(step)
                await push_step(step, steps)

            await queue.put(
                QuoteStreamEvent(
                    event="complete",
                    thinking_steps=result.thinking_steps,
                    data=_quote_to_api_response(result),
                )
            )
        except Exception as exc:
            await queue.put(
                QuoteStreamEvent(
                    event="error",
                    message=str(exc) or "询价处理失败",
                    thinking_steps=list(steps),
                )
            )
        finally:
            await queue.put(None)

    task = asyncio.create_task(worker())
    try:
        while True:
            item = await queue.get()
            if item is None:
                break
            yield item
    finally:
        await task


async def _stream_linear_quote(
    tools: AgentTools,
    *,
    user_message: str,
    history: list[ChatTurn] | None = None,
    previous_intent: LogisticsIntent | None = None,
) -> AsyncIterator[QuoteStreamEvent]:
    from utils.intent_defaults import build_combined_user_text
    queue: asyncio.Queue[QuoteStreamEvent | None] = asyncio.Queue()
    steps: list[ThinkingStep] = []

    async def push_step(step: ThinkingStep, all_steps: list[ThinkingStep]) -> None:
        await queue.put(
            QuoteStreamEvent(
                event="step",
                step=step,
                thinking_steps=list(all_steps),
            )
        )

    async def worker() -> None:
        nonlocal steps
        try:
            state: dict[str, object] = {
                "user_message": user_message,
                "history": history or [],
                "previous_intent": previous_intent,
                "policy_items": [],
            }

            await queue.put(
                QuoteStreamEvent(event="progress", message="正在分析物流参数…")
            )

            async def extract_callback(step: ThinkingStep, all_steps: list[ThinkingStep]) -> None:
                nonlocal steps
                steps = list(all_steps)
                await push_step(step, all_steps)

            intent, extract_steps = await tools.extract_logistics_intent(
                user_message,
                history=history,
                previous_intent=previous_intent,
                step_callback=extract_callback,
            )
            steps = list(extract_steps)
            state["intent"] = intent
            state["thinking_steps"] = steps

            await queue.put(
                QuoteStreamEvent(event="progress", message="正在校验运输政策…")
            )
            policy_items = tools.check_policy_compliance(intent)
            policy_step = ThinkingStep(
                step=6,
                title="政策合规检查",
                summary=f"命中 {len(policy_items)} 条政策提示",
                detail={"items": [item.model_dump() for item in policy_items]},
            )
            steps.append(policy_step)
            state["policy_items"] = policy_items
            state["thinking_steps"] = steps
            await push_step(policy_step, steps)

            await queue.put(
                QuoteStreamEvent(event="progress", message="正在推断邮编与偏远分区…")
            )
            context_text = build_combined_user_text(
                [turn for turn in (history or []) if turn.role == "user"],
                user_message,
            )
            postal_step = await tools.resolve_postal_with_trace(intent, context_text)
            steps.append(postal_step)
            await push_step(postal_step, steps)

            remote_status, remote_step = await tools.check_remote_area_with_trace(intent)
            steps.append(remote_step)
            state["remote_status"] = remote_status
            state["thinking_steps"] = steps
            await push_step(remote_step, steps)

            if tools.is_complete(intent):
                await queue.put(
                    QuoteStreamEvent(event="progress", message="正在匹配价目表并计算费用…")
                )
            else:
                await queue.put(
                    QuoteStreamEvent(event="progress", message="信息不完整，正在生成追问…")
                )

            result = await _finalize_quote_node(state, tools)
            for step in result.thinking_steps[len(steps) :]:
                steps.append(step)
                await push_step(step, steps)

            await queue.put(
                QuoteStreamEvent(
                    event="complete",
                    thinking_steps=result.thinking_steps,
                    data=_quote_to_api_response(result),
                )
            )
        except Exception as exc:
            await queue.put(
                QuoteStreamEvent(
                    event="error",
                    message=str(exc) or "询价处理失败",
                    thinking_steps=list(steps),
                )
            )
        finally:
            await queue.put(None)

    task = asyncio.create_task(worker())
    try:
        while True:
            item = await queue.get()
            if item is None:
                break
            yield item
    finally:
        await task


@traceable_step(name="QuoteGraph", run_type="chain")
async def run_quote_graph(
    tools: AgentTools,
    *,
    user_message: str,
    history: list[ChatTurn] | None = None,
    previous_intent: LogisticsIntent | None = None,
) -> LogisticsQuoteResponse:
    final: LogisticsQuoteResponse | None = None
    async for event in stream_quote_graph(
        tools,
        user_message=user_message,
        history=history,
        previous_intent=previous_intent,
    ):
        if event.event == "complete" and event.data is not None:
            api = event.data
            final = LogisticsQuoteResponse(
                status="complete" if api.success else "incomplete",
                intent=api.intent,  # type: ignore[arg-type]
                quote=api.quote,
                quote_options=api.quote_options,
                message=api.message,
                quote_intro=api.quote_intro,
                quote_footer=api.quote_footer,
                quote_option_messages=api.quote_option_messages,
                thinking_steps=api.thinking_steps,
                policy_items=api.policy_items,
                quote_preview=api.quote_preview,
            )
        elif event.event == "error":
            raise RuntimeError(event.message or "询价处理失败")
    if final is None:
        raise RuntimeError("QuoteGraph 未生成响应")
    return final
