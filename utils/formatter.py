"""报价格式化输出，模仿实际业务报价单风格。"""

from __future__ import annotations

from dataclasses import dataclass

from schemas.logistics import LogisticsIntent, QuoteBreakdown, QuoteOptionMessage, ShippingRateOption

REMOTE_PICKUP_HINT = (
    "由于偏远附加费较高，您也可以建议收件人直接前往我们的【印度海外仓】自提以节省费用。"
)


@dataclass(frozen=True)
class QuoteMessageBundle:
    intro: str
    footer: str
    options: list[QuoteOptionMessage]
    message: str


def _fmt_money(value: float, currency: str = "RMB") -> str:
    if float(value).is_integer():
        return f"{int(value)} {currency}"
    return f"{value:.2f} {currency}"


def _transport_label(option: ShippingRateOption) -> str:
    return "海运" if option.transport == "sea" else "空运"


def freight_subtotal(option: ShippingRateOption) -> float:
    """运费合计（主运费 + 超大件，不含派送）。"""
    if option.breakdown:
        return round(option.breakdown.freight_fee + option.breakdown.oversize_fee, 2)
    return round((option.main_fee or 0) + (option.oversize_fee or 0), 2)


def delivery_fee_amount(option: ShippingRateOption) -> float:
    if option.breakdown:
        return round(option.breakdown.delivery_fee, 2)
    return round(option.delivery_fee or 0, 2)


def door_to_door_total(option: ShippingRateOption) -> float:
    return round(freight_subtotal(option) + delivery_fee_amount(option), 2)


def _resolve_remote_flags(option: ShippingRateOption) -> tuple[bool, str | None]:
    breakdown = option.breakdown
    is_remote = option.is_remote or bool(breakdown and breakdown.is_remote)
    remote_type = option.remote_type or (breakdown.remote_type if breakdown else None)
    return is_remote, remote_type


def _remote_area_letter(remote_type: str | None) -> str:
    if remote_type == "REMOTE_A":
        return "A"
    if remote_type == "REMOTE_B":
        return "B"
    return "?"


def _resolve_delivery_base_fee(breakdown: QuoteBreakdown) -> float:
    if breakdown.delivery_base_fee is not None:
        return round(breakdown.delivery_base_fee, 2)
    return round(breakdown.delivery_unit_price * breakdown.delivery_chargeable_kg, 2)


def _resolve_delivery_min_fee(breakdown: QuoteBreakdown) -> float | None:
    if breakdown.delivery_min_fee is not None:
        return breakdown.delivery_min_fee
    for note in breakdown.billing_logic_notes:
        if note.startswith("派送费最低消费 "):
            try:
                return float(note.replace("派送费最低消费 ", "").replace(" RMB/票", ""))
            except ValueError:
                continue
    return None


def _format_delivery_fee_line(
    breakdown: QuoteBreakdown,
    remote_type: str | None,
    *,
    included_in_total: bool,
) -> str:
    prefix = "② 派送费"
    if not included_in_total:
        prefix = "② 派送费（参考，未计入上方总价）"

    base_fee = _resolve_delivery_base_fee(breakdown)
    final_fee = round(breakdown.delivery_fee, 2)
    min_fee = _resolve_delivery_min_fee(breakdown)
    min_applied = min_fee is not None and final_fee > base_fee + 0.004

    if remote_type == "REMOTE_B":
        core = (
            f"{prefix}（偏远B）：{breakdown.delivery_unit_price} RMB/KG × "
            f"{breakdown.delivery_chargeable_kg} KG"
        )
        if min_applied:
            return (
                f"{core} = {_fmt_money(base_fee)}，"
                f"最低消费 {_fmt_money(min_fee)}/票，按 {_fmt_money(final_fee)} 计"
            )
        return f"{core} = {_fmt_money(final_fee)}"

    if remote_type == "REMOTE_A":
        core = (
            f"{prefix}（偏远A）：(原分区单价 + 6) × {breakdown.delivery_chargeable_kg} KG"
        )
        if min_applied:
            return (
                f"{core} = {_fmt_money(base_fee)}，"
                f"最低消费 {_fmt_money(min_fee)}/票，按 {_fmt_money(final_fee)} 计"
            )
        return f"{core} = {_fmt_money(final_fee)}"

    core = (
        f"{prefix}：{breakdown.delivery_unit_price} RMB/KG × "
        f"{breakdown.delivery_chargeable_kg} KG"
    )
    if min_applied:
        return (
            f"{core} = {_fmt_money(base_fee)}，"
            f"最低消费 {_fmt_money(min_fee)}/票，按 {_fmt_money(final_fee)} 计"
        )
    return f"{core} = {_fmt_money(final_fee)}"


def _format_option_summary(option: ShippingRateOption, *, needs_delivery: bool) -> str:
    transport = _transport_label(option)
    eta = option.eta_hint or (option.breakdown.eta_hint if option.breakdown else "")
    eta_text = f"，时效 {eta}" if eta else ""
    remote_tag = ""
    if option.is_remote and option.remote_type:
        remote_tag = f"，偏远{_remote_area_letter(option.remote_type)}"

    if needs_delivery:
        total_text = _fmt_money(door_to_door_total(option))
        total_label = "含派送总计"
    else:
        total_text = _fmt_money(freight_subtotal(option))
        total_label = "运费合计（不含派送）"

    delivery_note = ""
    if not needs_delivery:
        delivery_note = f"，含派送总计 {_fmt_money(door_to_door_total(option))}"

    return (
        f"{transport} · {option.channel} · {option.cargo_code}："
        f"{total_label} {total_text}{delivery_note}，计费重 {option.chargeable_weight_kg} KG"
        f"{remote_tag}{eta_text}"
    )


def format_option_detail(
    option: ShippingRateOption,
    *,
    needs_delivery: bool,
) -> str:
    """单条方案的分项计费明细正文。"""
    breakdown = option.breakdown
    is_remote, remote_type = _resolve_remote_flags(option)
    lines: list[str] = [
        f"【{_transport_label(option)}方案 · {option.channel} · {option.cargo_code}】",
        _format_option_summary(option, needs_delivery=needs_delivery),
        "",
    ]

    if not breakdown:
        lines.append(f"① 主运费：{_fmt_money(option.main_fee or 0)}")
        delivery = option.delivery_fee or 0
        delivery_label = "② 派送费" if needs_delivery else "② 派送费（参考，未计入上方总价）"
        lines.append(f"{delivery_label}：{_fmt_money(delivery)}")
        if needs_delivery:
            lines.append(f"★ 含派送总计：{_fmt_money(door_to_door_total(option))}")
        else:
            lines.append(f"★ 运费合计（不含派送）：{_fmt_money(freight_subtotal(option))}")
            lines.append(f"★ 如需派送，总计：{_fmt_money(door_to_door_total(option))}")
        return "\n".join(lines)

    lines.append("【分项计费明细】")

    if breakdown.freight_unit == "RMB/CBM":
        lines.append(
            f"① 运费：{breakdown.freight_unit_price} {breakdown.freight_unit} × "
            f"{breakdown.chargeable_cbm} CBM = {_fmt_money(breakdown.freight_fee)}"
        )
    else:
        lines.append(
            f"① 运费：{breakdown.freight_unit_price} {breakdown.freight_unit} × "
            f"{breakdown.delivery_chargeable_kg} KG = {_fmt_money(breakdown.freight_fee)}"
        )

    lines.append(
        _format_delivery_fee_line(
            breakdown,
            remote_type if is_remote else None,
            included_in_total=needs_delivery,
        )
    )

    if is_remote:
        lines.append(REMOTE_PICKUP_HINT)

    if breakdown.oversize_flag:
        lines.append(
            f"③ 超大件附加费：{breakdown.oversize_pieces} 件 × "
            f"{_fmt_money(breakdown.oversize_fee / max(breakdown.oversize_pieces, 1))} = "
            f"{_fmt_money(breakdown.oversize_fee)}"
        )
    else:
        lines.append("③ 超大件附加费：未触发（单件≤100KG 且单边≤150CM）")

    lines.extend(
        [
            "",
            "【计费逻辑说明】",
            f"- 实重：{breakdown.actual_weight_kg} KG",
            f"- 体积重(L×W×H/5000)：{breakdown.volumetric_weight_kg} KG",
            f"- 比重换算(1:200)：{breakdown.ratio_weight_kg} KG",
            f"- 派送计费重取以上最大值：{breakdown.delivery_chargeable_kg} KG",
        ]
    )
    for note in breakdown.billing_logic_notes:
        lines.append(f"- {note}")

    subtotal = freight_subtotal(option)
    full_total = door_to_door_total(option)
    lines.extend(
        [
            "",
            f"★ 渠道：{option.channel} · {option.cargo_code} · {option.trade_term}",
            f"★ 时效：{breakdown.eta_hint or option.eta_hint or '请以实际船期/航班为准'}",
        ]
    )
    if needs_delivery:
        lines.append(f"★ 含派送总计：{_fmt_money(full_total)}")
    else:
        lines.append(f"★ 运费合计（不含派送）：{_fmt_money(subtotal)}")
        lines.append(f"★ 如需派送，总计：{_fmt_money(full_total)}")

    return "\n".join(lines)


def _format_quote_intro(
    intent: LogisticsIntent,
    primary: ShippingRateOption,
) -> str:
    needs_delivery = bool(intent.needs_delivery)
    dest = intent.destination or primary.destination
    cargo = intent.cargo_name or primary.cargo_type
    postal = intent.postal_code or "—"
    is_remote, remote_type = _resolve_remote_flags(primary)

    lines: list[str] = [
        f"您好！已为您核算「{cargo}」发往 {dest} 的印度专线报价如下：",
    ]

    if not needs_delivery:
        lines.extend(
            [
                "",
                "说明：默认展示推荐方案明细；总价为运费 + 超大件（如有），不含派送。派送费在明细中单独列出，并备注含派送总计。",
            ]
        )

    if is_remote:
        area_letter = _remote_area_letter(remote_type)
        lines.extend(
            [
                "",
                f"经系统查询，您的收货地址（邮编 {postal}）属于偏远地区 [{area_letter}]。",
            ]
        )

    return "\n".join(lines)


def _format_quote_footer(*, is_remote: bool) -> str:
    footer_note = "以上报价含燃油及常规附加费说明；特殊报关、保险等另计。"
    if is_remote:
        footer_note = "以上报价含燃油及常规附加费；偏远派送附加费见②派送费。"
    return "\n".join(
        [
            footer_note,
            "如需锁定舱位、确认运输方式或是否需要派送，请回复确认。",
        ]
    )


def build_quote_message_bundle(
    intent: LogisticsIntent,
    primary: ShippingRateOption,
    quote_options: list[ShippingRateOption] | None = None,
) -> QuoteMessageBundle:
    """构建可切换方案的报价文案：默认推荐方案明细 + 各方案 detail。"""
    quote_options = quote_options or [primary]
    needs_delivery = bool(intent.needs_delivery)
    is_remote, _ = _resolve_remote_flags(primary)

    intro = _format_quote_intro(intent, primary)
    footer = _format_quote_footer(is_remote=is_remote)

    option_messages: list[QuoteOptionMessage] = []
    for option in quote_options:
        is_primary = (
            option.transport == primary.transport
            and option.cargo_code == primary.cargo_code
        )
        transport_label = _transport_label(option)
        option_messages.append(
            QuoteOptionMessage(
                transport=option.transport,
                label=f"{transport_label} · {option.channel}",
                cargo_code=option.cargo_code,
                channel=option.channel,
                is_primary=is_primary,
                detail=format_option_detail(option, needs_delivery=needs_delivery),
            )
        )

    primary_detail = next(
        (item.detail for item in option_messages if item.is_primary),
        option_messages[0].detail if option_messages else "",
    )
    message = "\n\n".join(part for part in (intro, primary_detail, footer) if part)

    return QuoteMessageBundle(
        intro=intro,
        footer=footer,
        options=option_messages,
        message=message,
    )


def format_quote_response(
    intent: LogisticsIntent,
    primary: ShippingRateOption,
    quote_options: list[ShippingRateOption] | None = None,
) -> str:
    """兼容旧接口：返回默认推荐方案的完整报价文本。"""
    return build_quote_message_bundle(intent, primary, quote_options).message


def format_breakdown_summary(breakdown: QuoteBreakdown) -> str:
    return (
        f"运费 {_fmt_money(breakdown.freight_fee)} + "
        f"派送 {_fmt_money(breakdown.delivery_fee)} + "
        f"超大件 {_fmt_money(breakdown.oversize_fee)} = "
        f"总计 {_fmt_money(breakdown.total_fee)}"
    )
