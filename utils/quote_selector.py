from __future__ import annotations

from schemas.logistics import ShippingMethodPreference, ShippingRateOption
from utils.formatter import freight_subtotal


def _is_ddp_lane(option: ShippingRateOption) -> bool:
    """仅保留海派 HDDP / 空派 KDDP 专线，排除快递加急 KDDU 等。"""
    code = option.cargo_code or ""
    return code.startswith("HDDP") or code.startswith("KDDP")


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
) -> tuple[ShippingRateOption, list[ShippingRateOption]]:
    """组装对外展示报价：海派 / 空派 DDP（不含加急快递）。"""
    pref = preference or ShippingMethodPreference.ANY
    ddp_options = [opt for opt in all_options if _is_ddp_lane(opt)]

    curated: list[ShippingRateOption] = []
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
