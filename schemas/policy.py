from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

PolicyCategory = Literal[
    "channel_guide",
    "surcharge",
    "packaging",
    "certification",
    "cargo_note",
    "billing_rule",
    "delivery",
]


class PolicyDocument(BaseModel):
    doc_id: str
    category: PolicyCategory | str
    title: str
    content: str
    applies_to: list[str] = Field(default_factory=lambda: ["*"])
    keywords: list[str] = Field(default_factory=list)
    source_sheet: str = ""
    source_row: int | None = None


class PolicySearchResult(BaseModel):
    doc_id: str
    category: str
    title: str
    content: str
    score: float
    applies_to: list[str] = Field(default_factory=list)


class PolicyComplianceItem(BaseModel):
    level: Literal["info", "warning", "block"]
    rule_id: str
    message: str
    related_docs: list[str] = Field(default_factory=list)


class QuotePreviewLine(BaseModel):
    label: str
    amount: float
    unit: str | None = None


class QuotePreview(BaseModel):
    route: str
    cargo_name: str
    cargo_code: str = Field(default="", description="当前计费方案货类代码")
    transport_label: str = Field(default="", description="当前方案运输方式，如 海派/空运")
    chargeable_weight_kg: float | None = None
    chargeable_cbm: float | None = None
    lines: list[QuotePreviewLine] = Field(default_factory=list)
    total_fee: float
    currency: str = "RMB"
    policy_warnings: list[str] = Field(default_factory=list)
    eta_hint: str | None = None
