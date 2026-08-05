from __future__ import annotations

from schemas.logistics import Priority, ShippingMethodPreference, ShippingRateOption
from utils.formatter import freight_subtotal


def _is_ddp_lane(option: ShippingRateOption) -> bool:
    code = option.cargo_code or ""
    return code.startswith("HDDP") or code.startswith("KDDP")


def _is_express_lane(option: ShippingRateOption) -> bool:
    code = option.cargo_code or ""
    return code.startswith("KDDU") or option.service_level == "加急"


def _cheapest(options: list[ShippingRateOption], *, needs_delivery: bool) -> ShippingRateOption | None:
    if not options:
        return None
    if needs_delivery:
        return min(options, key=lambda item: item.total_fee)
    return min(options, key=freight_subtotal)


def _append_unique(target: list[ShippingRateOption], option: ShippingRateOption | None) -> None:
    if option is None:
        return
    if any(
        existing.cargo_code == option.cargo_code and existing.transport == option.transport
        for existing in target
    ):
        return
    target.append(option)


def build_presentation_quotes(
    all_options: list[ShippingRateOption],
    preference: ShippingMethodPreference | None,
    *,
    needs_delivery: bool = False,
    priority: Priority | None = None,
) -> tuple[ShippingRateOption, list[ShippingRateOption]]:
    """组装对外展示报价：默认 HDDP/KDDP；加急/最快时纳入 KDDU。"""
    pref = preference or ShippingMethodPreference.ANY
    pri = priority or Priority.NORMAL

    ddp_options = [opt for opt in all_options if _is_ddp_lane(opt)]
    express_options = [opt for opt in all_options if _is_express_lane(opt)]

    if pri in {Priority.EXPEDITED, Priority.FASTEST}:
        curated: list[ShippingRateOption] = []
        if express_options:
            _append_unique(curated, _cheapest(express_options, needs_delivery=needs_delivery))
        if pref in {ShippingMethodPreference.ANY, ShippingMethodPreference.SEA}:
            _append_unique(
                curated,
                _cheapest([opt for opt in ddp_options if opt.transport == "sea"], needs_delivery=needs_delivery),
            )
        if pref in {ShippingMethodPreference.ANY, ShippingMethodPreference.AIR}:
            _append_unique(
                curated,
                _cheapest([opt for opt in ddp_options if opt.transport == "air"], needs_delivery=needs_delivery),
            )
        if curated:
            primary = curated[0]
            return primary, curated

    if pri == Priority.CHEAPEST:
        pool = ddp_options or all_options
        primary = _cheapest(pool, needs_delivery=needs_delivery) or pool[0]
        curated = []
        if pref in {ShippingMethodPreference.ANY, ShippingMethodPreference.SEA}:
            _append_unique(
                curated,
                _cheapest([opt for opt in pool if opt.transport == "sea"], needs_delivery=needs_delivery),
            )
        if pref in {ShippingMethodPreference.ANY, ShippingMethodPreference.AIR}:
            _append_unique(
                curated,
                _cheapest([opt for opt in pool if opt.transport == "air"], needs_delivery=needs_delivery),
            )
        if not curated:
            curated = [primary]
        return primary, curated

    curated = []
    show_sea = pref in {ShippingMethodPreference.ANY, ShippingMethodPreference.SEA}
    show_air = pref in {ShippingMethodPreference.ANY, ShippingMethodPreference.AIR}

    if show_sea:
        _append_unique(
            curated,
            _cheapest([opt for opt in ddp_options if opt.transport == "sea"], needs_delivery=needs_delivery),
        )
    if show_air:
        _append_unique(
            curated,
            _cheapest([opt for opt in ddp_options if opt.transport == "air"], needs_delivery=needs_delivery),
        )

    if not curated:
        curated = ddp_options or all_options

    if not curated:
        raise ValueError("无可用报价方案")

    if pref == ShippingMethodPreference.SEA:
        primary = (
            _cheapest([opt for opt in curated if opt.transport == "sea"], needs_delivery=needs_delivery)
            or curated[0]
        )
    elif pref == ShippingMethodPreference.AIR:
        primary = (
            _cheapest([opt for opt in curated if opt.transport == "air"], needs_delivery=needs_delivery)
            or curated[0]
        )
    else:
        primary = _cheapest(curated, needs_delivery=needs_delivery) or curated[0]

    return primary, curated
