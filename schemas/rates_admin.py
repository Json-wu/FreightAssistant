from typing import Any

from pydantic import BaseModel, Field


class MetaRuleRow(BaseModel):
    rule_id: str
    description: str
    applies_to: str = Field(description="适用渠道，逗号分隔")
    logic_json: str = Field(description="logic 字段 JSON 字符串")


class SeaRateRow(BaseModel):
    cargo_code: str
    description: str = ""
    price: float
    unit: str = "RMB/CBM"
    channel: str = "印度海派DDP"
    notes: str | None = None


class AirRateRow(BaseModel):
    cargo_code: str
    tier: str
    price: float | None = None
    unit: str = "RMB/KG"
    description: str = ""


class DeliveryRateRow(BaseModel):
    zone: str
    transport: str = "sea"
    postal_prefixes: str = ""
    fee_per_kg: float = 0.0
    min_fee: float | None = None
    rule_type: str = "standard"
    surcharge_per_kg: float | None = None
    min_surcharge: float | None = None
    notes: str = ""


class RatesTablesResponse(BaseModel):
    meta: dict[str, Any] = Field(default_factory=dict)
    meta_rules: list[MetaRuleRow] = Field(default_factory=list)
    sea_rates: list[SeaRateRow] = Field(default_factory=list)
    air_rates: list[AirRateRow] = Field(default_factory=list)
    delivery_rates: list[DeliveryRateRow] = Field(default_factory=list)


class RatesTablesUpdateRequest(BaseModel):
    meta_rules: list[MetaRuleRow] = Field(default_factory=list)
    sea_rates: list[SeaRateRow] = Field(default_factory=list)
    air_rates: list[AirRateRow] = Field(default_factory=list)
    delivery_rates: list[DeliveryRateRow] = Field(default_factory=list)


class RatesConfigUpdateRequest(BaseModel):
    config: dict[str, Any]


class RatesOperationResponse(BaseModel):
    success: bool
    message: str
    meta: dict[str, Any] | None = None
