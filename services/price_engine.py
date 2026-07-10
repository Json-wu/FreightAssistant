import json
import math
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from schemas.logistics import (
    CargoValueType,
    LogisticsIntent,
    PackageDimension,
    QuoteBreakdown,
    ShippingFeeResult,
    ShippingMethodPreference,
    ShippingRateOption,
)
from utils.cargo_classifier import classify_cargo
from utils.intent_defaults import is_india_destination
from services.remote_area_check import RemoteAreaStatus, check_remote_status
from utils.delivery_rates import (
    extract_remote_params,
    get_delivery_rates,
    resolve_zone_delivery_base,
)

RATES_FILE = Path(__file__).resolve().parent.parent / "data" / "country_rates.json"
RATES_CONFIG_FILE = Path(__file__).resolve().parent.parent / "data" / "rates_config.json"
LB_TO_KG = 0.45359237

# 印度专线计费常量
INDIA_VOLUMETRIC_DIVISOR = 5000
CBM_TO_KG_RATIO = 200
SEA_MIN_CBM = 0.5
SEA_MIN_DELIVERY_FEE = 100.0
REMOTE_A_SURCHARGE_PER_KG = 6.0
REMOTE_A_MIN_SURCHARGE = 100.0
REMOTE_B_UNIT_PRICE = 15.0
REMOTE_B_MIN_FEE = 100.0
OVERSIZE_WEIGHT_KG = 100.0
OVERSIZE_SIDE_CM = 150.0
OVERSIZE_FEE_PER_PIECE = 100.0

FUEL_SURCHARGE_RATE = 0.10
USA_HEAVY_THRESHOLD_KG = 21.0
USA_HEAVY_UNIT_PRICE = 40.0
DEFAULT_UNIT_PRICE = 50.0

USA_ALIASES = frozenset({"美国", "usa", "us", "united states", "美利坚", "america"})
ODA_POSTAL_PREFIXES = frozenset({"18", "19", "78", "79"})

CARGO_VALUE_CANDIDATES: dict[CargoValueType, dict[str, list[str]]] = {
    CargoValueType.GENERAL: {
        "air_ddp": ["KDDP-1类", "KDDP-3类"],
        "sea_ddp": ["HDDP-2类", "HDDP-3类", "HDDP-4类"],
        "air_express": ["KDDU1"],
        "air_bulk": ["KDDPD1"],
    },
    CargoValueType.PLUG_IN_NO_BATTERY: {
        "air_ddp": ["KDDP-5类", "KDDP-3类"],
        "sea_ddp": ["HDDP-6类", "HDDP-5类"],
        "air_express": ["KDDU1"],
        "air_bulk": ["KDDPD2"],
    },
    CargoValueType.WITH_BATTERY: {
        "air_ddp": ["KDDP-移动电源", "KDDP-纯电池"],
        "sea_ddp": ["HDDP-8类"],
        "air_express": ["KDDU3"],
        "air_bulk": ["KDDPD2"],
    },
    CargoValueType.SPECIAL: {
        "air_ddp": ["KDDP-6类"],
        "sea_ddp": ["HDDP-8类"],
        "air_express": ["KDDU4"],
        "air_bulk": ["KDDPD3"],
    },
    CargoValueType.LIQUID: {
        "air_ddp": ["KDDP-化妆品"],
        "sea_ddp": ["HDDP-4类"],
        "air_express": ["KDDU4"],
        "air_bulk": ["KDDPD3"],
    },
    CargoValueType.POWDER: {
        "air_ddp": ["KDDP-3类"],
        "sea_ddp": ["HDDP-3类"],
        "air_express": ["KDDU1"],
        "air_bulk": ["KDDPD1"],
    },
}


@dataclass(frozen=True)
class ParsedWeightTier:
    label: str
    min_kg: float
    max_kg: float | None
    is_less_than: bool = False
    is_open_ended: bool = False
    is_exact_step: bool = False


@dataclass(frozen=True)
class IndiaCargoMetrics:
    actual_weight_kg: float
    total_cbm: float
    volumetric_weight_kg: float
    ratio_weight_kg: float
    delivery_chargeable_kg: float
    oversize_pieces: int
    oversize_flag: bool


@dataclass(frozen=True)
class DeliveryFeeResult:
    delivery_fee: float
    unit_price: float
    zone: str
    base_fee: float = 0.0
    min_ticket: float = 0.0
    is_remote: bool = False
    remote_type: str | None = None


def compute_remote_delivery_fee(
    *,
    chargeable_kg: float,
    base_unit_price: float,
    min_ticket: float,
    remote_status: RemoteAreaStatus,
    remote_b_unit_price: float = REMOTE_B_UNIT_PRICE,
    remote_b_min_fee: float = REMOTE_B_MIN_FEE,
    remote_a_surcharge_per_kg: float = REMOTE_A_SURCHARGE_PER_KG,
    remote_a_min_surcharge: float = REMOTE_A_MIN_SURCHARGE,
) -> DeliveryFeeResult:
    """根据偏远状态计算派送费。"""
    if remote_status == RemoteAreaStatus.REMOTE_B:
        base_fee = round(chargeable_kg * remote_b_unit_price, 2)
        delivery_fee = round(max(base_fee, remote_b_min_fee), 2)
        return DeliveryFeeResult(
            delivery_fee=delivery_fee,
            unit_price=remote_b_unit_price,
            zone="DB偏远B",
            base_fee=base_fee,
            min_ticket=remote_b_min_fee,
            is_remote=True,
            remote_type=RemoteAreaStatus.REMOTE_B.value,
        )

    if remote_status == RemoteAreaStatus.REMOTE_A:
        base_fee = round(base_unit_price * chargeable_kg, 2)
        remote_increment = max(chargeable_kg * remote_a_surcharge_per_kg, remote_a_min_surcharge)
        calculated_total = round(base_fee + remote_increment, 2)
        delivery_fee = round(max(calculated_total, min_ticket), 2)
        return DeliveryFeeResult(
            delivery_fee=delivery_fee,
            unit_price=round(base_unit_price + remote_a_surcharge_per_kg, 2),
            zone="DB偏远A",
            base_fee=calculated_total,
            min_ticket=min_ticket,
            is_remote=True,
            remote_type=RemoteAreaStatus.REMOTE_A.value,
        )

    base_fee = round(chargeable_kg * base_unit_price, 2)
    delivery_fee = round(max(base_fee, min_ticket), 2)
    return DeliveryFeeResult(
        delivery_fee=delivery_fee,
        unit_price=base_unit_price,
        zone="默认区",
        base_fee=base_fee,
        min_ticket=min_ticket,
        is_remote=False,
        remote_type=None,
    )


@lru_cache
def _load_rates() -> dict:
    with RATES_FILE.open(encoding="utf-8") as file:
        return json.load(file)


def reload_rates_caches() -> None:
    """价目表更新后清除缓存。"""
    _load_rates.cache_clear()
    from utils.cargo_classifier import clear_rate_description_cache

    clear_rate_description_cache()


def _normalize_destination(destination: str) -> str:
    return destination.strip().lower()


def _is_usa(destination: str) -> bool:
    normalized = _normalize_destination(destination)
    if normalized in USA_ALIASES:
        return True
    return any(alias.lower() in normalized for alias in USA_ALIASES if len(alias) > 2)


def _resolve_country_from_rates(destination: str) -> tuple[str, float]:
    rates = _load_rates()
    normalized = _normalize_destination(destination)

    for country, config in rates["countries"].items():
        if country == "default":
            continue
        aliases = {alias.lower() for alias in config.get("aliases", [])}
        if normalized in aliases or any(alias in normalized for alias in aliases):
            return country, float(config["unit_price"])

    default_price = float(rates["countries"]["default"]["unit_price"])
    return destination, default_price


def compute_total_cbm(
    dimensions: list[PackageDimension],
    total_cbm: float | None = None,
) -> float:
    if total_cbm is not None:
        return round(total_cbm, 4)
    cbm = 0.0
    for dim in dimensions:
        cbm += (dim.length_cm * dim.width_cm * dim.height_cm / 1_000_000) * dim.count
    return round(cbm, 4)


def compute_volumetric_weight_kg(
    dimensions: list[PackageDimension],
    divisor: int = INDIA_VOLUMETRIC_DIVISOR,
) -> float:
    total = 0.0
    for dim in dimensions:
        piece_volumetric = dim.length_cm * dim.width_cm * dim.height_cm / divisor
        total += piece_volumetric * dim.count
    return round(total, 3)


def detect_oversize_pieces(dimensions: list[PackageDimension]) -> int:
    oversize_count = 0
    for dim in dimensions:
        piece_weight = dim.weight_kg or 0.0
        sides = [dim.length_cm, dim.width_cm, dim.height_cm]
        is_oversize = piece_weight > OVERSIZE_WEIGHT_KG or any(side > OVERSIZE_SIDE_CM for side in sides)
        if is_oversize:
            oversize_count += dim.count
    return oversize_count


def compute_india_cargo_metrics(
    *,
    actual_weight_kg: float,
    dimensions: list[PackageDimension],
    total_cbm: float | None = None,
) -> IndiaCargoMetrics:
    cbm = compute_total_cbm(dimensions, total_cbm)
    volumetric_kg = compute_volumetric_weight_kg(dimensions)
    ratio_kg = round(cbm * CBM_TO_KG_RATIO, 3)
    delivery_chargeable_kg = round(max(actual_weight_kg, volumetric_kg, ratio_kg), 3)
    oversize_pieces = detect_oversize_pieces(dimensions)
    return IndiaCargoMetrics(
        actual_weight_kg=round(actual_weight_kg, 3),
        total_cbm=cbm,
        volumetric_weight_kg=volumetric_kg,
        ratio_weight_kg=ratio_kg,
        delivery_chargeable_kg=delivery_chargeable_kg,
        oversize_pieces=oversize_pieces,
        oversize_flag=oversize_pieces > 0,
    )


def calculate_india_sea_ddp(
    *,
    freight_unit_price: float,
    delivery_unit_price: float,
    metrics: IndiaCargoMetrics,
    min_cbm: float = SEA_MIN_CBM,
    min_delivery_fee: float = SEA_MIN_DELIVERY_FEE,
    delivery_fee: float | None = None,
    delivery_base_fee: float | None = None,
    delivery_min_fee: float | None = None,
    is_remote: bool = False,
    remote_type: str | None = None,
) -> QuoteBreakdown:
    chargeable_cbm = max(metrics.total_cbm, min_cbm)
    freight_fee = round(chargeable_cbm * freight_unit_price, 2)
    delivery_base_fee = (
        round(delivery_base_fee, 2)
        if delivery_base_fee is not None
        else round(metrics.delivery_chargeable_kg * delivery_unit_price, 2)
    )
    resolved_min_fee = delivery_min_fee if delivery_min_fee is not None else min_delivery_fee
    resolved_delivery_fee = (
        round(delivery_fee, 2)
        if delivery_fee is not None
        else round(max(delivery_base_fee, resolved_min_fee), 2)
    )
    oversize_fee = round(metrics.oversize_pieces * OVERSIZE_FEE_PER_PIECE, 2)
    total_fee = round(freight_fee + resolved_delivery_fee + oversize_fee, 2)

    notes = [
        f"计费立方数取 max(实际{metrics.total_cbm}CBM, 低消{min_cbm}CBM) = {chargeable_cbm}CBM",
        (
            f"派送计费重 = max(实重{metrics.actual_weight_kg}, "
            f"体积重{metrics.volumetric_weight_kg}, 比重换算{metrics.ratio_weight_kg}) "
            f"= {metrics.delivery_chargeable_kg}KG"
        ),
        f"派送费最低消费 {min_delivery_fee} RMB/票",
    ]
    if is_remote and remote_type:
        notes.append(f"偏远附加: {remote_type}")
    if metrics.oversize_flag:
        notes.append(
            f"触发超大件附加费：{metrics.oversize_pieces}件 × {OVERSIZE_FEE_PER_PIECE} RMB/件"
        )

    return QuoteBreakdown(
        freight_fee=freight_fee,
        freight_unit_price=freight_unit_price,
        freight_unit="RMB/CBM",
        chargeable_cbm=chargeable_cbm,
        delivery_fee=resolved_delivery_fee,
        delivery_unit_price=delivery_unit_price,
        delivery_chargeable_kg=metrics.delivery_chargeable_kg,
        delivery_base_fee=delivery_base_fee,
        delivery_min_fee=resolved_min_fee,
        ratio_weight_kg=metrics.ratio_weight_kg,
        volumetric_weight_kg=metrics.volumetric_weight_kg,
        actual_weight_kg=metrics.actual_weight_kg,
        oversize_fee=oversize_fee,
        oversize_pieces=metrics.oversize_pieces,
        oversize_flag=metrics.oversize_flag,
        total_fee=total_fee,
        billing_logic_notes=notes,
        eta_hint="开船后约30天提取，5-8天签收",
        is_remote=is_remote,
        remote_type=remote_type,
    )


def is_intent_complete(intent: LogisticsIntent) -> bool:
    """根据字段是否齐全判定可否进入计费。"""
    from utils.intent_defaults import compute_missing_fields

    return len(compute_missing_fields(intent)) == 0


def calculate_shipping_fee(intent: LogisticsIntent) -> ShippingFeeResult:
    """非印度专线或回退场景的简化计费。"""
    if not is_intent_complete(intent):
        missing = intent.missing_info or ["必要询价信息"]
        raise ValueError(f"询价信息不完整，缺少: {', '.join(missing)}")

    assert intent.destination is not None
    assert intent.total_weight is not None

    country_name, json_unit_price = _resolve_country_from_rates(intent.destination)
    weight_kg = intent.total_weight

    if _is_usa(intent.destination) and weight_kg > USA_HEAVY_THRESHOLD_KG:
        unit_price = USA_HEAVY_UNIT_PRICE
    elif _is_usa(intent.destination):
        unit_price = DEFAULT_UNIT_PRICE
    else:
        unit_price = json_unit_price

    base_fee = round(weight_kg * unit_price, 2)
    fuel_surcharge = round(base_fee * FUEL_SURCHARGE_RATE, 2)
    total_fee = round(base_fee + fuel_surcharge, 2)

    rates = _load_rates()
    return ShippingFeeResult(
        destination_country=country_name,
        weight_kg=round(weight_kg, 2),
        unit_price=unit_price,
        base_fee=base_fee,
        fuel_surcharge_rate=float(rates.get("fuel_surcharge_rate", FUEL_SURCHARGE_RATE)),
        fuel_surcharge=fuel_surcharge,
        total_fee=total_fee,
        currency=rates.get("currency", "CNY"),
    )


class ShippingCalculator:
    """基于 rates_config.json 的印度专线阶梯计费引擎。"""

    DEFAULT_SEA_DELIVERY_UNIT = 5.0

    def __init__(self, config_path: Path | None = None) -> None:
        path = config_path or RATES_CONFIG_FILE
        with path.open(encoding="utf-8") as file:
            self._config: dict[str, Any] = json.load(file)
        self._rates = self._config.get("rates", {})
        self._meta_rules = self._config.get("meta_rules", [])
        self._currency = self._config.get("meta", {}).get("currency", "RMB")
        self._delivery_fee_rates = get_delivery_rates(self._config)

    def resolve_country(self, destination: str) -> str | None:
        normalized = destination.strip().lower()
        primary = self._config.get("meta", {}).get("primary_country")
        aliases = [
            alias.lower() for alias in self._config.get("meta", {}).get("country_aliases", [])
        ]
        if any(alias in normalized or normalized in alias for alias in aliases):
            return primary
        if primary and primary.lower() in normalized:
            return primary
        for country in self._rates:
            if country.lower() in normalized:
                return country
        if primary and is_india_destination(destination):
            return primary
        return None

    @staticmethod
    def calc_volumetric_weight_kg(
        length_cm: float | None,
        width_cm: float | None,
        height_cm: float | None,
        divisor: int = INDIA_VOLUMETRIC_DIVISOR,
    ) -> float | None:
        if None in (length_cm, width_cm, height_cm):
            return None
        return round(length_cm * width_cm * height_cm / divisor, 3)

    @staticmethod
    def calc_chargeable_weight_kg(actual_kg: float, volumetric_kg: float | None) -> float:
        if volumetric_kg is None:
            return round(actual_kg, 3)
        return round(max(actual_kg, volumetric_kg), 3)

    @staticmethod
    def parse_weight_tier_label(label: str) -> ParsedWeightTier | None:
        text = label.strip()
        less_match = re.match(r"小于\s*([\d.]+)\s*KG", text, re.IGNORECASE)
        if less_match:
            upper = float(less_match.group(1))
            return ParsedWeightTier(label=text, min_kg=0.0, max_kg=upper, is_less_than=True)

        range_match = re.match(r"([\d.]+)\s*-\s*([\d.]+)\s*KG", text, re.IGNORECASE)
        if range_match:
            return ParsedWeightTier(
                label=text,
                min_kg=float(range_match.group(1)),
                max_kg=float(range_match.group(2)),
            )

        open_match = re.match(r"([\d.]+)\s*KG\+", text, re.IGNORECASE)
        if open_match:
            return ParsedWeightTier(
                label=text,
                min_kg=float(open_match.group(1)),
                max_kg=None,
                is_open_ended=True,
            )

        exact_match = re.match(r"^([\d.]+)\s*KG$", text, re.IGNORECASE)
        if exact_match:
            value = float(exact_match.group(1))
            return ParsedWeightTier(
                label=text,
                min_kg=value,
                max_kg=value,
                is_exact_step=True,
            )
        return None

    def match_weight_tier(
        self,
        weight_kg: float,
        tier_prices: dict[str, Any],
    ) -> tuple[str, dict[str, Any]] | None:
        parsed_tiers: list[tuple[ParsedWeightTier, str, dict[str, Any]]] = []
        for label, payload in tier_prices.items():
            if label.startswith("_") or not isinstance(payload, dict):
                continue
            parsed = self.parse_weight_tier_label(label)
            if parsed is not None:
                parsed_tiers.append((parsed, label, payload))

        if not parsed_tiers:
            return None

        exact_steps = [(t, l, p) for t, l, p in parsed_tiers if t.is_exact_step]
        if exact_steps:
            max_step = max(t.min_kg for t, _, _ in exact_steps)
            if weight_kg > max_step:
                return None
            step = 0.5
            rounded = max(math.ceil(weight_kg / step) * step, step)
            for tier, label, payload in sorted(exact_steps, key=lambda item: item[0].min_kg):
                if rounded <= tier.min_kg + 1e-9:
                    return label, payload
            return exact_steps[-1][1], exact_steps[-1][2]

        for tier, label, payload in parsed_tiers:
            if (
                not tier.is_open_ended
                and tier.max_kg is not None
                and not tier.is_less_than
                and tier.min_kg <= weight_kg <= tier.max_kg
            ):
                return label, payload

        open_ended = [(t, l, p) for t, l, p in parsed_tiers if t.is_open_ended and weight_kg >= t.min_kg]
        if open_ended:
            best = max(open_ended, key=lambda item: item[0].min_kg)
            return best[1], best[2]
        return None

    def _resolve_cargo_value_type(self, cargo_value_type: str | CargoValueType) -> CargoValueType:
        if isinstance(cargo_value_type, CargoValueType):
            return cargo_value_type
        mapping = {item.value: item for item in CargoValueType}
        return mapping.get(cargo_value_type, CargoValueType.GENERAL)

    def _get_min_cbm(self, cargo_code: str) -> float:
        for rule in self._meta_rules:
            logic = rule.get("logic", {})
            if logic.get("type") != "min_chargeable_cbm":
                continue
            cargo_types = logic.get("cargo_types")
            exclude = logic.get("exclude_cargo_types", [])
            if cargo_types and cargo_code not in cargo_types:
                continue
            if cargo_code in exclude:
                continue
            return float(logic.get("min_cbm", SEA_MIN_CBM))
        return SEA_MIN_CBM

    def _resolve_zone_delivery_base(
        self,
        transport: str,
        postal_code: str | None,
        unit_price: float | None = None,
    ) -> tuple[float, float, str]:
        """按邮编分区解析基础派送单价（不含 API 偏远判定）。"""
        fee_per_kg, min_ticket, zone = resolve_zone_delivery_base(
            self._delivery_fee_rates,
            transport,
            postal_code,
            default_unit=unit_price or self.DEFAULT_SEA_DELIVERY_UNIT,
            default_min_fee=SEA_MIN_DELIVERY_FEE,
        )
        return fee_per_kg, min_ticket, zone

    def _remote_fee_kwargs(self, transport: str) -> dict[str, float]:
        params = extract_remote_params(self._delivery_fee_rates, transport)
        return {
            "remote_b_unit_price": params.remote_b_unit_price,
            "remote_b_min_fee": params.remote_b_min_fee,
            "remote_a_surcharge_per_kg": params.remote_a_surcharge_per_kg,
            "remote_a_min_surcharge": params.remote_a_min_surcharge,
        }

    def _estimate_delivery_fee(
        self,
        transport: str,
        chargeable_kg: float,
        postal_code: str | None,
        unit_price: float | None = None,
        remote_status: RemoteAreaStatus = RemoteAreaStatus.NORMAL,
    ) -> DeliveryFeeResult:
        base_unit, min_ticket, zone = self._resolve_zone_delivery_base(
            transport,
            postal_code,
            unit_price,
        )
        remote_kwargs = self._remote_fee_kwargs(transport)

        if remote_status == RemoteAreaStatus.REMOTE_B:
            return compute_remote_delivery_fee(
                chargeable_kg=chargeable_kg,
                base_unit_price=base_unit,
                min_ticket=min_ticket,
                remote_status=RemoteAreaStatus.REMOTE_B,
                **remote_kwargs,
            )

        if remote_status == RemoteAreaStatus.REMOTE_A:
            return compute_remote_delivery_fee(
                chargeable_kg=chargeable_kg,
                base_unit_price=base_unit,
                min_ticket=min_ticket,
                remote_status=RemoteAreaStatus.REMOTE_A,
                **remote_kwargs,
            )

        prefix = (postal_code or "")[:2]
        params = extract_remote_params(self._delivery_fee_rates, transport)
        if prefix in params.oda_prefixes:
            base_fee = round(chargeable_kg * params.oda_unit_price, 2)
            delivery_fee = round(
                max(base_fee, params.oda_min_fee),
                2,
            )
            return DeliveryFeeResult(
                delivery_fee=delivery_fee,
                unit_price=params.oda_unit_price,
                zone="ODA偏远区",
                base_fee=base_fee,
                min_ticket=params.oda_min_fee,
                is_remote=False,
                remote_type=None,
            )

        normal = compute_remote_delivery_fee(
            chargeable_kg=chargeable_kg,
            base_unit_price=base_unit,
            min_ticket=min_ticket,
            remote_status=RemoteAreaStatus.NORMAL,
            **remote_kwargs,
        )
        return DeliveryFeeResult(
            delivery_fee=normal.delivery_fee,
            unit_price=normal.unit_price,
            zone=zone,
            base_fee=normal.base_fee,
            min_ticket=normal.min_ticket,
            is_remote=False,
            remote_type=None,
        )

    def _quote_india_sea_route(
        self,
        *,
        origin: str,
        destination: str,
        country: str,
        cargo_code: str,
        cargo_value_type: CargoValueType,
        metrics: IndiaCargoMetrics,
        flat: dict[str, Any],
        meta: dict[str, Any],
        postal_code: str | None,
        remote_status: RemoteAreaStatus = RemoteAreaStatus.NORMAL,
    ) -> ShippingRateOption:
        freight_unit_price = float(flat["price"])
        delivery = self._estimate_delivery_fee(
            "sea",
            metrics.delivery_chargeable_kg,
            postal_code,
            remote_status=remote_status,
        )
        breakdown = calculate_india_sea_ddp(
            freight_unit_price=freight_unit_price,
            delivery_unit_price=delivery.unit_price,
            metrics=metrics,
            min_cbm=self._get_min_cbm(cargo_code),
            min_delivery_fee=SEA_MIN_DELIVERY_FEE,
            delivery_fee=delivery.delivery_fee,
            delivery_base_fee=delivery.base_fee,
            delivery_min_fee=delivery.min_ticket,
            is_remote=delivery.is_remote,
            remote_type=delivery.remote_type,
        )
        breakdown.billing_logic_notes.append(f"派送分区: {delivery.zone}")

        return ShippingRateOption(
            origin=origin,
            destination=destination,
            country=country,
            channel=str(meta.get("channel", "印度海派DDP")),
            transport="sea",
            trade_term="DDP",
            cargo_code=cargo_code,
            cargo_type=cargo_value_type.value,
            weight_tier="_flat/CBM",
            actual_weight_kg=metrics.actual_weight_kg,
            volumetric_weight_kg=metrics.volumetric_weight_kg,
            chargeable_weight_kg=metrics.delivery_chargeable_kg,
            chargeable_cbm=breakdown.chargeable_cbm,
            unit_price=freight_unit_price,
            price_unit="RMB/CBM",
            main_fee=breakdown.freight_fee,
            delivery_fee=breakdown.delivery_fee,
            oversize_fee=breakdown.oversize_fee,
            oversize_flag=breakdown.oversize_flag,
            total_fee=breakdown.total_fee,
            currency=self._currency,
            eta_hint=breakdown.eta_hint,
            notes=breakdown.billing_logic_notes,
            breakdown=breakdown,
            is_remote=delivery.is_remote,
            remote_type=delivery.remote_type,
        )

    def _quote_tier_route(
        self,
        *,
        origin: str,
        destination: str,
        country: str,
        cargo_code: str,
        cargo_value_type: CargoValueType,
        metrics: IndiaCargoMetrics,
        tier_label: str,
        tier_data: dict[str, Any],
        meta: dict[str, Any],
        postal_code: str | None,
        remote_status: RemoteAreaStatus = RemoteAreaStatus.NORMAL,
    ) -> ShippingRateOption | None:
        price = tier_data.get("price")
        if price is None:
            return None

        chargeable_kg = metrics.delivery_chargeable_kg
        main_fee = round(chargeable_kg * float(price), 2)
        delivery = self._estimate_delivery_fee(
            "air",
            chargeable_kg,
            postal_code,
            remote_status=remote_status,
        )
        oversize_fee = round(metrics.oversize_pieces * OVERSIZE_FEE_PER_PIECE, 2)
        total_fee = round(main_fee + delivery.delivery_fee + oversize_fee, 2)

        billing_notes = [
            f"空派阶梯: {tier_label}",
            f"体积重/5000 与实重、比重1:200 择大计费",
            f"派送分区: {delivery.zone}",
        ]
        if delivery.is_remote and delivery.remote_type:
            billing_notes.append(f"偏远附加: {delivery.remote_type}")

        breakdown = QuoteBreakdown(
            freight_fee=main_fee,
            freight_unit_price=float(price),
            freight_unit="RMB/KG",
            chargeable_cbm=metrics.total_cbm,
            delivery_fee=delivery.delivery_fee,
            delivery_unit_price=delivery.unit_price,
            delivery_chargeable_kg=chargeable_kg,
            delivery_base_fee=delivery.base_fee,
            delivery_min_fee=delivery.min_ticket,
            ratio_weight_kg=metrics.ratio_weight_kg,
            volumetric_weight_kg=metrics.volumetric_weight_kg,
            actual_weight_kg=metrics.actual_weight_kg,
            oversize_fee=oversize_fee,
            oversize_pieces=metrics.oversize_pieces,
            oversize_flag=metrics.oversize_flag,
            total_fee=total_fee,
            billing_logic_notes=billing_notes,
            eta_hint="空派约8-10工作日",
            is_remote=delivery.is_remote,
            remote_type=delivery.remote_type,
        )

        return ShippingRateOption(
            origin=origin,
            destination=destination,
            country=country,
            channel=str(tier_data.get("channel") or meta.get("channel") or "印度空派DDP"),
            transport="air",
            trade_term="DDP",
            cargo_code=cargo_code,
            cargo_type=cargo_value_type.value,
            weight_tier=tier_label,
            actual_weight_kg=metrics.actual_weight_kg,
            volumetric_weight_kg=metrics.volumetric_weight_kg,
            chargeable_weight_kg=chargeable_kg,
            chargeable_cbm=metrics.total_cbm,
            unit_price=float(price),
            price_unit="RMB/KG",
            main_fee=main_fee,
            delivery_fee=delivery.delivery_fee,
            oversize_fee=oversize_fee,
            oversize_flag=metrics.oversize_flag,
            total_fee=total_fee,
            currency=self._currency,
            eta_hint=breakdown.eta_hint,
            notes=breakdown.billing_logic_notes,
            breakdown=breakdown,
            is_remote=delivery.is_remote,
            remote_type=delivery.remote_type,
        )

    def _quote_single_cargo_code(
        self,
        *,
        origin: str,
        destination: str,
        country: str,
        cargo_code: str,
        cargo_value_type: CargoValueType,
        metrics: IndiaCargoMetrics,
        postal_code: str | None,
        remote_status: RemoteAreaStatus = RemoteAreaStatus.NORMAL,
    ) -> ShippingRateOption | None:
        country_rates = self._rates.get(country, {})
        cargo_rates = country_rates.get(cargo_code)
        if not isinstance(cargo_rates, dict):
            return None

        meta = cargo_rates.get("_meta", {})
        flat = cargo_rates.get("_flat")
        if isinstance(flat, dict):
            return self._quote_india_sea_route(
                origin=origin,
                destination=destination,
                country=country,
                cargo_code=cargo_code,
                cargo_value_type=cargo_value_type,
                metrics=metrics,
                flat=flat,
                meta=meta,
                postal_code=postal_code,
                remote_status=remote_status,
            )

        tier_prices = {
            key: value
            for key, value in cargo_rates.items()
            if not key.startswith("_") and isinstance(value, dict)
        }
        matched = self.match_weight_tier(metrics.delivery_chargeable_kg, tier_prices)
        if not matched:
            return None
        tier_label, tier_data = matched
        return self._quote_tier_route(
            origin=origin,
            destination=destination,
            country=country,
            cargo_code=cargo_code,
            cargo_value_type=cargo_value_type,
            metrics=metrics,
            tier_label=tier_label,
            tier_data=tier_data,
            meta=meta,
            postal_code=postal_code,
            remote_status=remote_status,
        )

    def _resolve_cargo_codes(
        self,
        *,
        cargo_name: str | None,
        cargo_value_type: CargoValueType,
        sea_cargo_code: str | None,
        air_cargo_code: str | None,
        shipping_method_preference: ShippingMethodPreference | None,
        chargeable_kg: float,
    ) -> list[str]:
        """按品名匹配的货类代码构建计费列表；无品名匹配时回退货值属性候选。"""
        category = classify_cargo(cargo_name, cargo_value_type)
        pref = shipping_method_preference or ShippingMethodPreference.ANY
        codes: list[str] = []

        show_sea = pref in {ShippingMethodPreference.ANY, ShippingMethodPreference.SEA}
        show_air = pref in {ShippingMethodPreference.ANY, ShippingMethodPreference.AIR}

        resolved_sea = sea_cargo_code or category.sea_cargo_code
        resolved_air = air_cargo_code or category.air_cargo_code

        if show_sea and resolved_sea:
            codes.append(resolved_sea)
        if show_air and resolved_air:
            codes.append(resolved_air)

        if codes:
            return list(dict.fromkeys(codes))

        candidates = CARGO_VALUE_CANDIDATES.get(
            cargo_value_type,
            CARGO_VALUE_CANDIDATES[CargoValueType.GENERAL],
        )
        route_filters: dict[ShippingMethodPreference, set[str]] = {
            ShippingMethodPreference.SEA: {"sea_ddp"},
            ShippingMethodPreference.AIR: {"air_ddp"},
            ShippingMethodPreference.ANY: {"sea_ddp", "air_ddp"},
        }
        allowed = route_filters.get(pref, route_filters[ShippingMethodPreference.ANY])

        fallback: list[str] = []
        for route_type, route_codes in candidates.items():
            if route_type not in allowed:
                continue
            if route_type == "air_bulk" and chargeable_kg > 10:
                continue
            fallback.extend(route_codes)
        return list(dict.fromkeys(fallback))

    def get_best_rate(
        self,
        origin: str,
        destination: str,
        weight: float,
        cargo_value_type: str | CargoValueType,
        *,
        dimensions: list[PackageDimension] | None = None,
        total_cbm: float | None = None,
        postal_code: str | None = None,
        shipping_method_preference: ShippingMethodPreference | None = None,
        cargo_name: str | None = None,
        sea_cargo_code: str | None = None,
        air_cargo_code: str | None = None,
        remote_status: RemoteAreaStatus = RemoteAreaStatus.NORMAL,
    ) -> list[ShippingRateOption]:
        country = self.resolve_country(destination)
        if country is None:
            return []

        resolved_type = self._resolve_cargo_value_type(cargo_value_type)
        dims = dimensions or []
        metrics = compute_india_cargo_metrics(
            actual_weight_kg=float(weight),
            dimensions=dims,
            total_cbm=total_cbm,
        )

        cargo_codes = self._resolve_cargo_codes(
            cargo_name=cargo_name,
            cargo_value_type=resolved_type,
            sea_cargo_code=sea_cargo_code,
            air_cargo_code=air_cargo_code,
            shipping_method_preference=shipping_method_preference,
            chargeable_kg=metrics.delivery_chargeable_kg,
        )

        options: list[ShippingRateOption] = []
        for cargo_code in cargo_codes:
            quote = self._quote_single_cargo_code(
                origin=origin,
                destination=destination,
                country=country,
                cargo_code=cargo_code,
                cargo_value_type=resolved_type,
                metrics=metrics,
                postal_code=postal_code,
                remote_status=remote_status,
            )
            if quote is not None:
                options.append(quote)

        options.sort(key=lambda item: item.total_fee)
        return options

    async def get_best_rate_from_intent(
        self,
        intent: LogisticsIntent,
        remote_status: RemoteAreaStatus | None = None,
    ) -> list[ShippingRateOption]:
        assert intent.origin is not None
        assert intent.destination is not None
        assert intent.total_weight is not None
        assert intent.cargo_value_type is not None

        if remote_status is None and intent.postal_code:
            remote_status = await check_remote_status(intent.postal_code)
        elif remote_status is None:
            remote_status = RemoteAreaStatus.NORMAL

        return self.get_best_rate(
            origin=intent.origin,
            destination=intent.destination,
            weight=intent.total_weight,
            cargo_value_type=intent.cargo_value_type,
            dimensions=intent.dimensions,
            total_cbm=intent.total_cbm,
            postal_code=intent.postal_code,
            shipping_method_preference=intent.shipping_method_preference,
            cargo_name=intent.cargo_name,
            sea_cargo_code=intent.sea_cargo_code,
            air_cargo_code=intent.air_cargo_code,
            remote_status=remote_status,
        )
