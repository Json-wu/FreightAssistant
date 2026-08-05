import re

from collections.abc import AsyncIterator, Awaitable, Callable

from schemas.logistics import (
    ChatTurn,
    FollowUpMessage,
    LogisticsIntent,
    LogisticsQuoteResponse,
    ShippingFeeResult,
    ShippingRateOption,
)
from schemas.quote_stream import QuoteStreamEvent
from schemas.thinking import ThinkingStep, ThinkingStepStatus, step_timer
from services.agent_tools import AgentTools, QuoteGraphRunner
from services.llm_client import LangChainLLMClient
from services.policy_service import PolicyService
from services.postal_lookup_service import PostalLookupService
from services.price_engine import ShippingCalculator, calculate_shipping_fee, is_intent_complete, reload_rates_caches
from services.remote_area_check import RemoteAreaStatus, check_remote_status
from utils.config import Settings
from utils.dimension_parser import apply_route_overrides_from_text, enrich_intent_from_text
from utils.formatter import build_quote_message_bundle
from utils.intent_defaults import (
    build_combined_user_text,
    compute_missing_fields,
    merge_intents,
    normalize_logistics_intent,
    resolve_needs_delivery,
    resolve_postal_code,
    is_india_destination,
)
from utils.quote_selector import build_presentation_quotes
from utils.tracing import (
    TRACE_AI_THINKING,
    TRACE_ANALYZE_LOGISTICS,
    TRACE_PROCESS_LOGIC,
    record_thinking_steps,
    traceable_step,
)

LOGISTICS_SYSTEM_PROMPT = """\
你是 FreightAssistant，一名跨国物流询价助手。请从用户的自然语言描述中提取结构化询价信息。

规则：
1. 提取 origin、destination、postal_code（目的地邮编）、cargo_name（品名）、total_weight（总实重kg）、total_cbm（总方数）。
2. dimensions 必须为列表，每一箱单独一条记录，包含 length_cm、width_cm、height_cm、count、weight_kg。
3. 尺寸解析挑战：遇到如 "56X47X48 cm"、"69*31*45cm" 必须拆成 length_cm=56, width_cm=47, height_cm=48（三个独立数字字段），不可保留原始字符串。
4. cargo_value_type 枚举：普货、插电不含电池、带电、特种、液体、粉末。例如"插电，没有电池"→插电不含电池。
5. cargo_name 必须准确提取货物品名（如热转印机、羽毛球拍），品名将用于匹配 HDDP/KDDP 货类，不要遗漏。
6. shipping_method_preference 枚举：海派、空派、不限。用户提到海运/海派/海卡→海派；空派/空运→空派；未指定时填「不限」（系统将分别计算海派与空派明细）。
7. needs_delivery 布尔值：用户明确提到派送/到门/送货上门/门到门/含派送→true；提到自提/不含派送/派送费另算→false；未提及→false。
8. priority 枚举：普通、加急、最快、最省钱、平衡。用户未说加急/最快时填「普通」。
9. 邮编：根据 origin/destination 自行推断（孟买400001、金奈600001、那加兰邦797001 等）；不要把邮编放入 missing_info。
10. 目的地必须与用户原文一致：金奈≠孟买，不得将印度目的地默认写成孟买；用户写「印度金奈」时 destination 必须为金奈/Chennai。
11. cargo_name 是货物品名（如热转印机、羽毛球拍），「普货/带电」等是 cargo_value_type，禁止把 cargo_name 填成「普货」。
12. 必填：origin、destination、total_weight、cargo_value_type、cargo_name，以及 dimensions 或 total_cbm 至少一项。
13. missing_info 仅允许写入：出发地、目的地、总实重、每箱尺寸或总方数、货值类型、品名。禁止写入邮编、运输方式偏好、优先级、货类代码、是否需要派送。
14. 不要填写 sea_cargo_code / air_cargo_code，货类由系统根据品名自动匹配价目表。
15. 你只负责提取信息，严禁估算或编造任何运费价格。
16. 用户可能分多条消息补充询价信息。必须合并对话历史中已出现的所有有效字段，不得丢弃前轮已提供的出发地、目的地、品名、重量、尺寸等。
17. 当前消息仅补充缺失项时，保留历史轮次中已有的有效字段；用户明确修改某字段时，以最新说法为准。
18. 当 origin、destination、cargo_name、total_weight、cargo_value_type 及 dimensions/total_cbm 均已齐全时，missing_info 必须返回空数组 []。
19. 多轮改箱数：「再增加一箱/再加两箱」= 在上一轮箱数上累加；「改成2箱」= 绝对箱数。须同步更新 dimensions[].count，以及按比例放大 total_weight / total_cbm（单箱尺寸与单箱 weight_kg 不变）。
"""

FOLLOW_UP_SYSTEM_PROMPT = """\
你是 FreightAssistant，一名跨国物流询价助手。用户的信息尚不完整，请根据 missing_info 列表，用简洁、友好的中文向用户追问缺失信息。
一次只问必要问题，语气专业但不生硬。不要猜测或提及具体运费价格，不要输出报价单或 ①②③ 分项格式。
禁止追问邮编、运输方式偏好、优先级——这些由系统自动处理。
信息齐全后的正式报价由系统计费引擎生成，你无需在此环节报价。
"""

StepCallback = Callable[[ThinkingStep, list[ThinkingStep]], Awaitable[None]]


class LogisticsService:
    def __init__(
        self,
        settings: Settings,
        *,
        llm_client: LangChainLLMClient,
    ) -> None:
        self._settings = settings
        self._llm = llm_client
        self._calculator = ShippingCalculator()
        self._postal_lookup = PostalLookupService(llm_client)
        self._policy = PolicyService()
        self._graph = QuoteGraphRunner(AgentTools(self, self._policy))

    def reload_policy_index(self) -> None:
        self._policy.reload()
        reload_rates_caches()
        self._calculator = ShippingCalculator()

    @traceable_step(name=TRACE_ANALYZE_LOGISTICS, run_type="llm")
    async def _extract_raw_intent(
        self,
        user_message: str,
        history: list[ChatTurn] | None = None,
    ) -> LogisticsIntent:
        user_history = [turn for turn in (history or []) if turn.role == "user"]
        messages: list[dict[str, str]] = [
            {"role": "system", "content": LOGISTICS_SYSTEM_PROMPT},
        ]
        for turn in user_history:
            messages.append({"role": turn.role, "content": turn.content})
        messages.append({"role": "user", "content": user_message})

        return await self._llm.ainvoke_structured(
            response_model=LogisticsIntent,
            messages=messages,
            run_name=TRACE_ANALYZE_LOGISTICS,
        )

    @traceable_step(name=TRACE_AI_THINKING, run_type="chain")
    async def _extract_intent_with_trace(
        self,
        user_message: str,
        history: list[ChatTurn] | None = None,
        previous_intent: LogisticsIntent | None = None,
        *,
        step_callback: StepCallback | None = None,
    ) -> tuple[LogisticsIntent, list[ThinkingStep]]:
        steps: list[ThinkingStep] = []
        user_history = [turn for turn in (history or []) if turn.role == "user"]

        async def _emit(step: ThinkingStep) -> None:
            steps.append(step)
            if step_callback is not None:
                await step_callback(step, list(steps))

        t0 = step_timer()
        raw_intent = await self._extract_raw_intent(user_message, history)
        if previous_intent is not None:
            raw_intent = merge_intents(previous_intent, raw_intent)
        await _emit(
            ThinkingStep(
                step=1,
                title="AI 意图提取",
                summary=(
                    f"识别 {raw_intent.origin or '?'} → {raw_intent.destination or '?'}，"
                    f"实重 {raw_intent.total_weight or '?'} kg"
                    + (f"（合并 {len(user_history)} 轮用户历史）" if user_history else "")
                ),
                detail=raw_intent.model_dump(mode="json"),
                duration_ms=round((step_timer() - t0) * 1000, 1),
            )
        )

        t1 = step_timer()
        combined_text = build_combined_user_text(user_history, user_message)
        enriched = enrich_intent_from_text(raw_intent, combined_text)
        if previous_intent is not None:
            enriched = merge_intents(previous_intent, enriched)
        enriched = apply_route_overrides_from_text(
            enriched,
            user_message,
            context_text=combined_text,
        )
        enriched.needs_delivery = resolve_needs_delivery(combined_text, enriched.needs_delivery)
        enriched_dims = len(enriched.dimensions) - len(raw_intent.dimensions)
        await _emit(
            ThinkingStep(
                step=2,
                title="尺寸正则补全",
                summary=(
                    f"共 {len(enriched.dimensions)} 箱尺寸"
                    + (f"，规则补全 {enriched_dims} 条" if enriched_dims > 0 else "")
                ),
                detail=enriched.model_dump(mode="json"),
                duration_ms=round((step_timer() - t1) * 1000, 1),
            )
        )

        t2 = step_timer()
        intent = normalize_logistics_intent(enriched)
        await _emit(
            ThinkingStep(
                step=3,
                title="默认策略应用",
                summary=(
                    f"邮编 {intent.postal_code or '未推断'} · "
                    f"运输 {intent.shipping_method_preference.value if intent.shipping_method_preference else '不限'} · "
                    f"时效 {intent.priority.value if intent.priority else '普通'}"
                ),
                detail={
                    "postal_code": intent.postal_code,
                    "shipping_method_preference": (
                        intent.shipping_method_preference.value
                        if intent.shipping_method_preference
                        else None
                    ),
                    "priority": intent.priority.value if intent.priority else None,
                    "missing_info_filtered": intent.missing_info,
                },
                duration_ms=round((step_timer() - t2) * 1000, 1),
            )
        )

        await _emit(
            ThinkingStep(
                step=4,
                title="品名货类匹配",
                summary=(
                    f"海派 {intent.sea_cargo_code or '待回退'} · "
                    f"空派 {intent.air_cargo_code or '待回退'}"
                ),
                detail={
                    "cargo_name": intent.cargo_name,
                    "sea_cargo_code": intent.sea_cargo_code,
                    "air_cargo_code": intent.air_cargo_code,
                    "reason": intent.cargo_category_reason,
                },
            )
        )

        complete = is_intent_complete(intent)
        await _emit(
            ThinkingStep(
                step=5,
                title="信息完整性校验",
                status=ThinkingStepStatus.DONE if complete else ThinkingStepStatus.SKIPPED,
                summary="信息完整，进入计费" if complete else f"缺少：{', '.join(compute_missing_fields(intent))}",
                detail={
                    "complete": complete,
                    "missing_info": compute_missing_fields(intent),
                },
            )
        )

        record_thinking_steps(steps)
        return intent, steps

    async def parse_logistics_intent(
        self,
        user_message: str,
        history: list[ChatTurn] | None = None,
        previous_intent: LogisticsIntent | None = None,
    ) -> LogisticsIntent:
        """从用户自然语言中提取跨国物流询价意图。"""
        intent, _ = await self._extract_intent_with_trace(
            user_message,
            history=history,
            previous_intent=previous_intent,
        )
        return intent

    @traceable_step(name="生成追问话术", run_type="llm")
    async def _generate_follow_up(self, intent: LogisticsIntent) -> tuple[str, ThinkingStep]:
        missing_fields = compute_missing_fields(intent)
        t0 = step_timer()
        follow_up = await self._llm.ainvoke_structured(
            response_model=FollowUpMessage,
            messages=[
                {"role": "system", "content": FOLLOW_UP_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": (
                        f"已提取信息: {intent.model_dump_json(ensure_ascii=False)}\n"
                        f"缺失信息: {', '.join(missing_fields)}"
                    ),
                },
            ],
            run_name="生成追问话术",
        )
        follow_step = ThinkingStep(
            step=8,
            title="生成追问话术",
            summary=f"向用户追问 {len(missing_fields)} 项缺失信息",
            detail={"missing_info": missing_fields, "message": follow_up.message},
            duration_ms=round((step_timer() - t0) * 1000, 1),
        )
        return follow_up.message, follow_step

    @staticmethod
    def _legacy_option_from_fee(
        intent: LogisticsIntent,
        fee_result: ShippingFeeResult,
    ) -> ShippingRateOption:
        assert intent.origin is not None
        assert intent.destination is not None
        return ShippingRateOption(
            origin=intent.origin,
            destination=intent.destination,
            country=fee_result.destination_country,
            channel="通用专线",
            transport="air",
            trade_term="DDP",
            cargo_code="通用",
            cargo_type=intent.cargo_value_type.value if intent.cargo_value_type else "普货",
            weight_tier="标准",
            actual_weight_kg=fee_result.weight_kg,
            chargeable_weight_kg=fee_result.weight_kg,
            unit_price=fee_result.unit_price,
            price_unit="CNY/KG",
            main_fee=fee_result.base_fee,
            delivery_fee=fee_result.fuel_surcharge,
            total_fee=fee_result.total_fee,
            currency=fee_result.currency,
            notes=["legacy_country_rates"],
        )

    async def _resolve_postal_with_trace(
        self,
        intent: LogisticsIntent,
        context_text: str | None = None,
    ) -> ThinkingStep:
        """规则优先，失败时对印度目的地调用 LLM 推断邮编。"""
        t0 = step_timer()
        existing = intent.postal_code
        rule_postal = resolve_postal_code(intent.destination, existing)

        if rule_postal:
            if rule_postal != intent.postal_code:
                intent.postal_code = rule_postal
            source = "user" if existing and re.sub(r"\D", "", existing)[:6] == rule_postal else "rule"
            return ThinkingStep(
                step=6,
                title="邮编推断",
                summary=f"{'用户/意图' if source == 'user' else '规则匹配'} → {rule_postal}",
                detail={
                    "postal_code": rule_postal,
                    "destination": intent.destination,
                    "source": source,
                },
                duration_ms=round((step_timer() - t0) * 1000, 1),
            )

        if not is_india_destination(intent.destination):
            return ThinkingStep(
                step=6,
                title="邮编推断",
                status=ThinkingStepStatus.SKIPPED,
                summary="非印度目的地，跳过邮编推断",
                detail={"destination": intent.destination},
                duration_ms=round((step_timer() - t0) * 1000, 1),
            )

        t_llm = step_timer()
        inference = await self._postal_lookup.infer_india_postal_code(
            intent.destination,
            origin=intent.origin,
            context_text=context_text,
        )
        llm_ms = round((step_timer() - t_llm) * 1000, 1)

        if inference.postal_code:
            intent.postal_code = inference.postal_code
            place = inference.resolved_place or intent.destination
            return ThinkingStep(
                step=6,
                title="邮编推断",
                summary=f"AI 推断 → {inference.postal_code}（{place}）",
                detail={
                    "postal_code": inference.postal_code,
                    "destination": intent.destination,
                    "source": "llm",
                    "resolved_place": inference.resolved_place,
                    "confidence": inference.confidence,
                    "reason": inference.reason,
                    "llm_duration_ms": llm_ms,
                },
                duration_ms=round((step_timer() - t0) * 1000, 1),
            )

        return ThinkingStep(
            step=6,
            title="邮编推断",
            status=ThinkingStepStatus.SKIPPED,
            summary="规则与 AI 均未能推断邮编",
            detail={
                "destination": intent.destination,
                "source": "none",
                "llm_reason": inference.reason,
                "llm_confidence": inference.confidence,
                "llm_duration_ms": llm_ms,
            },
            duration_ms=round((step_timer() - t0) * 1000, 1),
        )

    async def _check_remote_area_with_trace(
        self,
        intent: LogisticsIntent,
    ) -> tuple[RemoteAreaStatus | None, ThinkingStep]:
        """查询 K5 偏远接口；每次印度目的地询价均执行。"""
        t0 = step_timer()

        if not is_india_destination(intent.destination):
            return None, ThinkingStep(
                step=7,
                title="偏远地区查询",
                status=ThinkingStepStatus.SKIPPED,
                summary="非印度目的地，跳过偏远查询",
                detail={"destination": intent.destination},
                duration_ms=round((step_timer() - t0) * 1000, 1),
            )

        if not intent.postal_code:
            return None, ThinkingStep(
                step=7,
                title="偏远地区查询",
                status=ThinkingStepStatus.SKIPPED,
                summary="无可用邮编，跳过偏远 API 查询",
                detail={
                    "destination": intent.destination,
                    "hint": "请补充 6 位印度邮编或在目的地中写明城市/邦名",
                },
                duration_ms=round((step_timer() - t0) * 1000, 1),
            )

        remote_status = await check_remote_status(intent.postal_code)
        is_remote = remote_status != RemoteAreaStatus.NORMAL
        status_labels = {
            RemoteAreaStatus.NORMAL: "非偏远",
            RemoteAreaStatus.REMOTE_A: "偏远 A（DB偏远A）",
            RemoteAreaStatus.REMOTE_B: "偏远 B（DB偏远B）",
        }
        return remote_status, ThinkingStep(
            step=7,
            title="偏远地区查询",
            summary=(
                f"邮编 {intent.postal_code} → {status_labels.get(remote_status, remote_status.value)}"
            ),
            detail={
                "postal_code": intent.postal_code,
                "destination": intent.destination,
                "remote_status": remote_status.value,
                "is_remote": is_remote,
            },
            duration_ms=round((step_timer() - t0) * 1000, 1),
        )

    async def _calculate_rates(
        self,
        intent: LogisticsIntent,
        remote_status: RemoteAreaStatus | None = None,
    ) -> list[ShippingRateOption]:
        options = await self._calculator.get_best_rate_from_intent(
            intent,
            remote_status=remote_status,
        )
        if options:
            return options
        if is_india_destination(intent.destination):
            raise ValueError(
                f"印度专线未能匹配可用价目：destination={intent.destination!r}, "
                f"cargo_name={intent.cargo_name!r}, "
                f"sea={intent.sea_cargo_code!r}, air={intent.air_cargo_code!r}"
            )
        legacy_fee = calculate_shipping_fee(intent)
        return [self._legacy_option_from_fee(intent, legacy_fee)]

    @staticmethod
    def _summarize_options(options: list[ShippingRateOption]) -> list[dict[str, object]]:
        return [
            {
                "transport": opt.transport,
                "service_level": opt.service_level,
                "channel": opt.channel,
                "cargo_code": opt.cargo_code,
                "total_fee": opt.total_fee,
                "chargeable_weight_kg": opt.chargeable_weight_kg,
            }
            for opt in options
        ]

    @traceable_step(name=TRACE_PROCESS_LOGIC, run_type="chain")
    async def process_quote_request(
        self,
        user_message: str,
        history: list[ChatTurn] | None = None,
        previous_intent: LogisticsIntent | None = None,
    ) -> LogisticsQuoteResponse:
        """提取意图；信息完整则调用 ShippingCalculator 报价，否则 AI 追问。"""
        if self._settings.use_quote_graph:
            return await self._graph.run(
                user_message,
                history=history,
                previous_intent=previous_intent,
            )

        intent, steps = await self._extract_intent_with_trace(
            user_message,
            history=history,
            previous_intent=previous_intent,
        )

        context_text = build_combined_user_text(
            [turn for turn in (history or []) if turn.role == "user"],
            user_message,
        )
        steps.append(await self._resolve_postal_with_trace(intent, context_text))
        remote_status, remote_step = await self._check_remote_area_with_trace(intent)
        steps.append(remote_step)

        if is_intent_complete(intent):
            t0 = step_timer()
            all_options = await self._calculate_rates(intent, remote_status=remote_status)
            remote_info = {
                "is_remote": remote_status is not None and remote_status != RemoteAreaStatus.NORMAL,
                "remote_type": remote_status.value if remote_status and remote_status != RemoteAreaStatus.NORMAL else None,
                "postal_code": intent.postal_code,
            }
            if not any(opt.is_remote for opt in all_options) and remote_info["is_remote"]:
                remote_info["note"] = "API 判定偏远但当前方案未含派送费项"
            steps.append(
                ThinkingStep(
                    step=8,
                    title="价目表计费引擎",
                    summary=f"匹配 {len(all_options)} 条可用方案",
                    detail={
                        "options_preview": self._summarize_options(all_options[:8]),
                        "total_candidates": len(all_options),
                        "remote_check": remote_info,
                    },
                    duration_ms=round((step_timer() - t0) * 1000, 1),
                )
            )

            t1 = step_timer()
            primary, quote_options = build_presentation_quotes(
                all_options,
                intent.shipping_method_preference,
                needs_delivery=intent.needs_delivery,
                priority=intent.priority,
            )
            steps.append(
                ThinkingStep(
                    step=9,
                    title="方案筛选与展示",
                    summary=(
                        f"展示 {len(quote_options)} 条海派/空派方案，"
                        f"默认推荐 {'海运' if primary.transport == 'sea' else '空运'}"
                        f"（{'含派送' if intent.needs_delivery else '不含派送'}）"
                    ),
                    detail={
                        "presentation": self._summarize_options(quote_options),
                        "primary": {
                            "transport": primary.transport,
                            "service_level": primary.service_level,
                            "total_fee": primary.total_fee,
                        },
                    },
                    duration_ms=round((step_timer() - t1) * 1000, 1),
                )
            )

            bundle = build_quote_message_bundle(intent, primary, quote_options)
            steps.append(
                ThinkingStep(
                    step=10,
                    title="生成报价话术",
                    summary="已输出推荐方案分项明细，支持海派/空派切换",
                    detail={"message_preview": bundle.message[:500] + ("…" if len(bundle.message) > 500 else "")},
                )
            )
            record_thinking_steps(steps)
            return LogisticsQuoteResponse(
                status="complete",
                intent=intent,
                quote=primary,
                quote_options=quote_options,
                message=bundle.message,
                quote_intro=bundle.intro,
                quote_footer=bundle.footer,
                quote_option_messages=bundle.options,
                thinking_steps=steps,
            )

        message, follow_step = await self._generate_follow_up(intent)
        steps.append(follow_step)
        record_thinking_steps(steps)
        return LogisticsQuoteResponse(
            status="incomplete",
            intent=intent,
            quote=None,
            quote_options=[],
            message=message,
            thinking_steps=steps,
        )

    async def stream_quote_request(
        self,
        user_message: str,
        history: list[ChatTurn] | None = None,
        previous_intent: LogisticsIntent | None = None,
    ) -> AsyncIterator[QuoteStreamEvent]:
        """流式询价：每完成一步推送 thinking step。"""
        if self._settings.use_quote_graph:
            async for event in self._graph.stream(
                user_message,
                history=history,
                previous_intent=previous_intent,
            ):
                yield event
            return

        yield QuoteStreamEvent(event="progress", message="正在处理询价…")
        result = await self.process_quote_request(
            user_message,
            history=history,
            previous_intent=previous_intent,
        )
        from services.quote_graph import _quote_to_api_response

        for idx, step in enumerate(result.thinking_steps):
            yield QuoteStreamEvent(
                event="step",
                step=step,
                thinking_steps=result.thinking_steps[: idx + 1],
            )
        yield QuoteStreamEvent(
            event="complete",
            thinking_steps=result.thinking_steps,
            data=_quote_to_api_response(result),
        )

    async def close(self) -> None:
        return None

    def reload_calculator(self) -> None:
        self.reload_policy_index()
