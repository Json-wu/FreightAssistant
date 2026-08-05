from enum import Enum
import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from schemas.policy import PolicyComplianceItem, QuotePreview
from schemas.thinking import ThinkingStep


class CargoValueType(str, Enum):
    GENERAL = "普货"
    PLUG_IN_NO_BATTERY = "插电不含电池"
    WITH_BATTERY = "带电"
    SPECIAL = "特种"
    LIQUID = "液体"
    POWDER = "粉末"


class ShippingMethodPreference(str, Enum):
    SEA = "海派"
    AIR = "空派"
    ANY = "不限"


class Priority(str, Enum):
    NORMAL = "普通"
    EXPEDITED = "加急"
    FASTEST = "最快"
    CHEAPEST = "最省钱"
    BALANCED = "平衡"


class PackageDimension(BaseModel):
    length_cm: float = Field(..., gt=0, description="长(cm)")
    width_cm: float = Field(..., gt=0, description="宽(cm)")
    height_cm: float = Field(..., gt=0, description="高(cm)")
    count: int = Field(default=1, ge=1, description="相同规格箱数")
    weight_kg: float | None = Field(default=None, gt=0, description="单箱实重(kg)，可选")


class ChatTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1)


class LogisticsIntent(BaseModel):
    """跨国物流询价的结构化意图。"""

    origin: str | None = Field(default=None, description="出发地")
    destination: str | None = Field(default=None, description="目的地（城市/国家）")
    postal_code: str | None = Field(
        default=None,
        description="目的地邮编；可根据城市自动推断，无需用户填写",
    )
    cargo_name: str | None = Field(default=None, description="货物品名")
    dimensions: list[PackageDimension] = Field(
        default_factory=list,
        description="每箱长宽高；须将如 56X47X48cm 拆分为独立数字字段",
    )
    total_weight: float | None = Field(default=None, gt=0, description="总实重(kg)")
    total_cbm: float | None = Field(default=None, gt=0, description="总方数(CBM)，若用户提供")
    cargo_value_type: CargoValueType | None = Field(
        default=None,
        description="货值/属性类型：普货、插电不含电池、带电、特种等",
    )
    shipping_method_preference: ShippingMethodPreference | None = Field(
        default=None,
        description="运输方式偏好：海派/空派/不限；未指定时默认不限",
    )
    priority: Priority | None = Field(
        default=None,
        description="时效/价格优先级；未指定时默认普通",
    )
    needs_delivery: bool = Field(
        default=False,
        description="是否明确要求含派送；未指定时默认不含派送（派送费另列）",
    )
    missing_info: list[str] = Field(
        default_factory=list,
        description="仅含需用户补充的必填项（不含邮编、运输方式、优先级）",
    )
    sea_cargo_code: str | None = Field(
        default=None,
        description="海派货类代码，如 HDDP-8类，由品名匹配价目表",
    )
    air_cargo_code: str | None = Field(
        default=None,
        description="空派货类代码，如 KDDP-5类，由品名匹配价目表",
    )
    cargo_category_reason: str | None = Field(
        default=None,
        description="货类匹配依据说明",
    )

    @field_validator("dimensions", mode="before")
    @classmethod
    def normalize_dimensions(cls, value: list) -> list:
        if not value:
            return []
        normalized = []
        for item in value:
            if isinstance(item, dict):
                normalized.append(item)
            elif hasattr(item, "model_dump"):
                normalized.append(item.model_dump())
        return normalized


class LogisticsIntentRequest(BaseModel):
    message: str = Field(..., min_length=1, description="用户的物流询价描述")
    history: list[ChatTurn] = Field(
        default_factory=list,
        description="本轮之前的对话历史（不含当前 message）",
    )
    previous_intent: LogisticsIntent | None = Field(
        default=None,
        description="上一轮解析出的意图，用于多轮补全",
    )


class QuoteRequest(BaseModel):
    text: str = Field(..., min_length=1, description="用户当前输入")
    client_id: str | None = Field(
        default=None,
        description="客户端标识，用于持久化该客户端的聊天记录",
    )
    history: list[ChatTurn] = Field(
        default_factory=list,
        description="本轮之前的对话历史（不含当前 text）",
    )
    previous_intent: LogisticsIntent | None = Field(
        default=None,
        description="上一轮解析出的意图，用于多轮补全",
    )


class QuoteBreakdown(BaseModel):
    """印度专线分项计费结果。"""

    freight_fee: float = Field(description="主运费")
    freight_unit_price: float
    freight_unit: str
    chargeable_cbm: float
    delivery_fee: float = Field(description="派送费")
    delivery_unit_price: float
    delivery_chargeable_kg: float
    delivery_base_fee: float | None = Field(
        default=None,
        description="按单价×计费重计算的派送费（未应用最低消费前）",
    )
    delivery_min_fee: float | None = Field(
        default=None,
        description="派送费最低消费（RMB/票），触发时实收取 max(base, min)",
    )
    ratio_weight_kg: float = Field(description="比重1:200换算重量")
    volumetric_weight_kg: float = Field(description="体积重(LWH/5000)")
    actual_weight_kg: float
    oversize_fee: float = 0
    oversize_pieces: int = 0
    oversize_flag: bool = False
    total_fee: float
    currency: str = "RMB"
    billing_logic_notes: list[str] = Field(default_factory=list)
    eta_hint: str = ""
    is_remote: bool = Field(default=False, description="是否为偏远地址")
    remote_type: str | None = Field(default=None, description="偏远类型：REMOTE_A / REMOTE_B")


class ShippingFeeResult(BaseModel):
    destination_country: str
    weight_kg: float
    unit_price: float = Field(description="单价（元/kg）")
    base_fee: float = Field(description="基础运费（元）")
    fuel_surcharge_rate: float = Field(default=0.10)
    fuel_surcharge: float = Field(description="燃油附加费（元）")
    total_fee: float = Field(description="总运费（元）")
    currency: str = "CNY"


class ShippingRateOption(BaseModel):
    """单条运输路径报价，供 AI 对比选择。"""

    origin: str
    destination: str
    country: str
    channel: str
    transport: str
    service_level: str = Field(default="普通", description="服务等级：普通 / 加急")
    trade_term: str
    cargo_code: str
    cargo_type: str
    weight_tier: str
    actual_weight_kg: float
    volumetric_weight_kg: float | None = None
    chargeable_weight_kg: float
    chargeable_cbm: float | None = None
    unit_price: float
    price_unit: str
    main_fee: float
    delivery_fee: float | None = None
    oversize_fee: float = 0
    oversize_flag: bool = False
    total_fee: float
    currency: str = "RMB"
    eta_hint: str | None = None
    notes: list[str] = Field(default_factory=list)
    breakdown: QuoteBreakdown | None = None
    is_remote: bool = Field(default=False, description="是否为偏远地址")
    remote_type: str | None = Field(default=None, description="偏远类型：REMOTE_A / REMOTE_B")


class QuoteOptionMessage(BaseModel):
    """单条运输方案的分项计费明细（供前端切换展示）。"""

    transport: str = Field(description="sea / air")
    label: str = Field(description="展示标签，如 海运 · 印度海派DDP")
    cargo_code: str
    channel: str
    is_primary: bool = False
    detail: str = Field(description="该方案的分项计费明细正文")


class QuoteApiResponse(BaseModel):
    success: bool = Field(description="请求是否成功处理")
    intent: LogisticsIntent | None = Field(default=None, description="解析出的物流意图")
    quote: ShippingRateOption | None = Field(
        default=None,
        description="默认推荐方案（普通时效），信息不完整时为 null",
    )
    quote_options: list[ShippingRateOption] = Field(
        default_factory=list,
        description="展示用报价单（海派/空派 DDP 方案）",
    )
    message: str = Field(description="AI 回复话术或错误提示")
    quote_intro: str | None = Field(default=None, description="报价开头说明（不含方案明细）")
    quote_footer: str | None = Field(default=None, description="报价结尾说明")
    quote_option_messages: list[QuoteOptionMessage] = Field(
        default_factory=list,
        description="各运输方案计费明细，供前端切换",
    )
    thinking_steps: list[ThinkingStep] = Field(
        default_factory=list,
        description="AI 解析与计费思考过程",
    )
    policy_items: list[PolicyComplianceItem] = Field(
        default_factory=list,
        description="政策合规提示",
    )
    quote_preview: QuotePreview | None = Field(
        default=None,
        description="结构化运单预览",
    )
    user_message_id: str | None = Field(default=None, description="本轮用户消息 ID")
    assistant_message_id: str | None = Field(default=None, description="本轮 AI 回复消息 ID")


class FollowUpMessage(BaseModel):
    """信息不完整时，AI 生成的追问话术。"""

    message: str = Field(..., description="根据 missing_info 向用户追问的友好话术")


class PostalCodeInference(BaseModel):
    """AI 根据目的地描述推断印度 PIN 码（6 位）。"""

    postal_code: str | None = Field(
        default=None,
        description="印度 6 位 PIN 码；无法可靠推断时为 null",
    )
    resolved_place: str | None = Field(
        default=None,
        description="推断所依据的标准化城市/邦名",
    )
    confidence: Literal["high", "medium", "low"] = Field(
        default="medium",
        description="推断置信度",
    )
    reason: str = Field(default="", description="推断依据简述")

    @field_validator("postal_code")
    @classmethod
    def normalize_postal_code(cls, value: str | None) -> str | None:
        if value is None:
            return None
        digits = re.sub(r"\D", "", value)
        if len(digits) >= 6:
            return digits[:6]
        return None


class LogisticsQuoteResponse(BaseModel):
    status: Literal["complete", "incomplete"] = Field(
        description="complete=信息完整已报价，incomplete=信息不足需追问",
    )
    intent: LogisticsIntent
    quote: ShippingRateOption | None = None
    quote_options: list[ShippingRateOption] = Field(default_factory=list)
    message: str = Field(..., description="报价摘要或追问话术")
    quote_intro: str | None = None
    quote_footer: str | None = None
    quote_option_messages: list[QuoteOptionMessage] = Field(default_factory=list)
    thinking_steps: list[ThinkingStep] = Field(
        default_factory=list,
        description="AI 解析与计费思考过程",
    )
    policy_items: list[PolicyComplianceItem] = Field(
        default_factory=list,
        description="政策合规提示",
    )
    quote_preview: QuotePreview | None = Field(
        default=None,
        description="结构化运单预览",
    )
