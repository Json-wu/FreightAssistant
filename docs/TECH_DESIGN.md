# FreightAssistant 架构升级技术设计

> 版本：v1.0 · 日期：2026-07-22  
> 数据源：`data/shipping_rates.xlsx`（价目、类目、政策唯一来源）

---

## 1. 设计目标

| 目标 | 说明 |
|------|------|
| **确定性定价** | 价格 100% 由 `price_engine` + `rates_config.json` 计算，LLM 禁止输出金额 |
| **政策全覆盖** | Excel 中全部政策因素可检索、可校验、可追踪 |
| **Tool Use 边界** | Agent 只决策「何时调用哪个工具」，工具内部为确定性 Python |
| **可观测** | LangSmith 追踪 + Thinking Steps + 实施状态文档 |
| **可测试** | 计费回归 + 政策索引 + 工具契约 pytest |

---

## 2. 现状基线（已实现）

```
用户输入
  → LLM 结构化提取 LogisticsIntent（LangChain with_structured_output）
  → 规则层补全（dimension_parser / intent_defaults / cargo_classifier）
  → 邮编推断（规则 + LLM）
  → 偏远查询（K5 API）
  → ShippingCalculator（rates_config.json）
  → 模板格式化（formatter）
  → ChatSession 持久化
```

**LangSmith Trace 名称：**

- `处理逻辑` — `process_quote_request`
- `AI思考过程` — `_extract_intent_with_trace`
- `分析物流参数` — LLM 结构化调用

---

## 3. Excel 政策因素清单

`shipping_rates.xlsx` 共 15 个 Sheet，政策相关映射如下：

| Sheet | 类型 | 用途 |
|-------|------|------|
| 目录导航 | 渠道政策 | 各渠道优势、适用货类、交货仓库 |
| 印度海派DDP | 价目 + 附加费 + 派送分区 | HDDP 类目、附加费、注意事项 |
| 印度空派DDP | 价目 + 附加费 + 派送分区 | KDDP 类目、体积重规则说明 |
| DDP大包价 | 价目 + 备注 | 0.5–10KG 大包规则、品名附加费 |
| 印度空运快递到门 | 价目 + 附加费 | KDDU 快递、超重附加费 |
| 印度空运DAP&DDU | 价目 | 机场价、BOE 货件说明 |
| 印度海运DDU | 价目 | 低消 5CBM、码头价 |
| 电池包装规范 | 包装政策 | 纯电包装、报关 WH 限制 |
| 22强制BIS产品清单参考 | 认证政策 | 强制 BIS 认证产品 |
| 下单渠道代码 | 索引 | KDDP/KDDU 代码映射 |
| ODA邮编 | 派送政策 | 偏远分区（已有 prefix index） |
| DDP箱单模板 / 空运不含税模板 / 订舱单 | 操作模板 | 文档类，暂不向量检索 |

**可执行 meta_rules（已在 convert 脚本固化，共 15 条）：**

体积重、海派比重换算、CBM 低消、报关最低重、派送低消、ODA 偏远、燃油、品名附加费、网钻附加、超功率电池、快递超重、仓租、关税预付等。

---

## 4. 目标架构

```mermaid
flowchart TB
    subgraph Client
        UI[Chat UI + 运单预览 + Thinking]
    end

    subgraph API
        QuoteAPI["POST /api/v1/quote"]
        PolicyAPI["GET /api/v1/policies/search"]
    end

    subgraph Orchestration
        Graph[QuoteGraph / LangGraph 状态机]
        Tools[Agent Tools 层]
    end

    subgraph Deterministic
        Engine[price_engine]
        Policy[PolicyService 混合检索]
        Classifier[cargo_classifier]
    end

    subgraph Data
        Excel[(shipping_rates.xlsx)]
        JSON[(rates_config.json + policy_corpus)]
    end

    UI --> QuoteAPI
    QuoteAPI --> Graph
    Graph --> Tools
    Tools --> Engine
    Tools --> Policy
    Tools --> Classifier
    Excel -->|convert_excel.py| JSON
    Policy --> JSON
    Engine --> JSON
```

---

## 5. 模块设计

### 5.1 政策语料提取 — `scripts/convert_excel.py`

新增 `build_policy_corpus()`，输出写入 `rates_config.json` 的 `policy_corpus` 字段：

```python
class PolicyDocument(TypedDict):
    doc_id: str           # 唯一 ID
    category: str         # channel_guide | surcharge | packaging | certification | cargo_note | billing_rule | delivery
    title: str
    content: str
    applies_to: list[str] # 渠道 / 货类 / *
    keywords: list[str]   # 检索用
    source_sheet: str
    source_row: int | None
```

**提取规则：**

1. **目录导航** → 每行渠道优势一条 `channel_guide`
2. **各价目 Sheet** → `surcharges` 数组 → `surcharge`；货类 `description`/`notes` → `cargo_note`
3. **电池包装规范** → 每段 `packaging_requirement`
4. **BIS 清单** → 每产品一行 `certification`（品名 + IS 编号）
5. **meta_rules** → 每条 `billing_rule`（description + applies_to）
6. **channels.delivery_zones** → `delivery` 分区说明

### 5.2 政策服务 — `services/policy_service.py`

```python
class PolicySearchResult(BaseModel):
    doc_id: str
    category: str
    title: str
    content: str
    score: float
    applies_to: list[str]

class PolicyComplianceItem(BaseModel):
    level: Literal["info", "warning", "block"]
    rule_id: str
    message: str
    related_docs: list[str]

class PolicyService:
    def reload(self) -> None: ...
    def search(self, query: str, *, category: str | None = None, limit: int = 5) -> list[PolicySearchResult]: ...
    def check_compliance(self, intent: LogisticsIntent) -> list[PolicyComplianceItem]: ...
```

**检索策略（混合，无外部向量 DB）：**

1. 关键词倒排索引（cargo_name、destination、cargo_value_type 扩展 query）
2. TF-IDF 余弦相似度（`sklearn` 可选；首版纯 Python BM25 简化版）
3. 类目过滤：`applies_to` 与 intent 渠道/货类匹配加权

**合规校验（确定性规则）：**

| 条件 | 级别 | 规则 |
|------|------|------|
| 品名命中 BIS 清单 | warning | 需 BIS 认证，建议确认涉证渠道 |
| cargo_value_type=带电/纯电池 | info | 返回电池包装规范 |
| 单件 >100kg 或单边 >150cm | info | 超大件 +100 RMB/件（引擎已算，政策侧提示） |
| 印度 + 无邮编 | warning | 派送/偏远无法精确判定 |

### 5.3 Agent Tools — `services/agent_tools.py`

所有工具为 async 函数，供 Graph 或直连调用：

| Tool | 输入 | 输出 | 说明 |
|------|------|------|------|
| `extract_logistics_intent` | message, history, previous_intent | LogisticsIntent | 包装现有 LLM 提取 |
| `enrich_intent_rules` | intent, text | LogisticsIntent | 规则补全（非 LLM） |
| `search_policies` | query, category? | list[PolicySearchResult] | 政策检索 |
| `check_policy_compliance` | intent | list[PolicyComplianceItem] | 合规检查 |
| `resolve_postal_code` | intent, context | intent + step | 邮编推断 |
| `check_remote_area` | postal_code | RemoteAreaStatus | K5 API |
| `calculate_shipping_rates` | intent, remote_status | list[ShippingRateOption] | **唯一定价入口** |
| `build_quote_response` | intent, options | LogisticsQuoteResponse | 格式化 |

### 5.4 询价状态机 — `services/quote_graph.py`

```python
class QuoteState(TypedDict):
    user_message: str
    history: list[ChatTurn]
    previous_intent: LogisticsIntent | None
    intent: LogisticsIntent | None
    policy_items: list[PolicyComplianceItem]
    thinking_steps: list[ThinkingStep]
    remote_status: RemoteAreaStatus | None
    quote_options: list[ShippingRateOption]
    response: LogisticsQuoteResponse | None
```

**节点与边：**

```
extract_intent → enrich_intent → check_policies → resolve_postal
  → check_remote → [complete?] → calculate_rates → present_quote → END
                              → generate_follow_up → END
```

**增量路径（Phase 2 优化）：**

- 若 `previous_intent` 存在且仅 weight 变化 → 跳过 extract，直接 `calculate_rates`

**Feature Flag：** `Settings.use_quote_graph: bool = True`（默认启用新编排）

### 5.5 运单预览 — 前端 + Schema

新增 `QuotePreview` 响应字段（可选，与现有字段并存）：

```python
class QuotePreviewLine(BaseModel):
    label: str
    amount: float
    unit: str | None = None

class QuotePreview(BaseModel):
    route: str                    # 深圳 → 孟买
    cargo_name: str
    cargo_codes: dict[str, str]   # sea/air
    chargeable_weight_kg: float
    chargeable_cbm: float | None
    lines: list[QuotePreviewLine]
    total_fee: float
    currency: str
    policy_warnings: list[str]
    eta_hint: str | None
```

PC 端右侧面板：`#quotePreviewPanel`，与 Thinking 面板 Tab 切换。

### 5.6 Priority 启用 — `utils/quote_selector.py`

| priority | 行为 |
|----------|------|
| 最快 / 加急 | 优先 KDDU 快递方案（若可用） |
| 最省钱 | min total_fee |
| 普通 / 平衡 | 现有 HDDP/KDDP 逻辑 |

### 5.7 MCP Server（Phase 3）

包名：`freight_mcp/`（避免与官方 `mcp` SDK 包名冲突）。

`freight_mcp/server.py` 暴露：

- `query_rate(cargo_code, weight_kg, transport)`
- `search_policies(query)`
- `list_cargo_codes()`

启动：`PYTHONPATH=. python -m freight_mcp.server`

### 5.8 Phase 3 其余能力

| 能力 | 实现 | Flag / 脚本 |
|------|------|-------------|
| LangGraph 正式图化 | `services/langgraph_quote.py` | `USE_LANGGRAPH=true` |
| +5kg 增量短路 | `utils/incremental_intent.py` | 图入口 `detect_incremental` |
| 向量 RAG | `vector_policy_index.py` + `search_async` | `USE_VECTOR_POLICY_SEARCH` + `build_policy_vector_index.py` |
| 汇率工具 | `exchange_rate_service.py` | Frankfurter，无 Key |
| LangSmith Eval | `upload_langsmith_eval.py` | 上传 `mock_cases.json` |

---

## 6. API 变更

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/api/v1/quote` | 响应增加 `policy_items`, `quote_preview` |
| POST | `/api/v1/quote/stream` | SSE：progress / step / complete / error |
| GET | `/api/v1/policies/search?q=` | 政策检索（调试/管理） |

向后兼容：旧字段全部保留。

---

## 7. 目录结构（新增）

```
docs/
  TECH_DESIGN.md
  IMPLEMENTATION_STATUS.md
freight_mcp/
  server.py
services/
  policy_service.py
  agent_tools.py
  quote_graph.py
  langgraph_quote.py
  vector_policy_index.py
  exchange_rate_service.py
  rate_query_service.py
schemas/
  policy.py
  quote_stream.py
scripts/
  convert_excel.py
  build_policy_vector_index.py
  upload_langsmith_eval.py
utils/
  incremental_intent.py
```

---

## 8. 实施步骤与验收标准

| Step | 内容 | 自测 |
|------|------|------|
| 0–8 | Phase 1–2（见 IMPLEMENTATION_STATUS） | ✅ |
| 9 | LangGraph 正式图化 | `pytest tests/test_quote_graph.py` |
| 10 | +5kg 增量短路 | `pytest tests/test_incremental_intent.py` |
| 11 | 向量 RAG | `test_phase3_services` + build 脚本 |
| 12 | MCP Server | `python -m freight_mcp.server` |
| 13 | 汇率 API Agent | `test_exchange_rate_service` |
| 14 | LangSmith Eval | `upload_langsmith_eval.py` |

---

## 9. 依赖变更

```txt
langgraph>=0.4.0
mcp>=2.0.0
qdrant-client>=1.9.0   # 可选；本地 JSON 向量可不装 Qdrant 服务
```

---

## 10. 设计自检清单

- [x] 价格仍只由 `price_engine` 输出
- [x] Excel 全部政策 Sheet 有提取方案
- [x] 与现有 LangSmith / Thinking Steps 兼容
- [x] API 向后兼容
- [x] 每步有 pytest 验收
- [x] Feature flag 可回退旧 pipeline（`USE_LANGGRAPH=false`）
- [x] MCP 包名不遮蔽官方 SDK

---

## 11. 风险与缓解

| 风险 | 缓解 |
|------|------|
| BIS 清单英文品名难匹配 | 关键词 + 品类词映射；warning 非 block |
| LangGraph 增加延迟 | 节点内无额外 LLM；仅编排 |
| Excel 更新后 policy 过期 | convert 脚本 + admin 保存触发 reload |
| 向量检索依赖 Embedding API | 默认关；关键词检索始终可用 |
| 本地包名 `mcp/` 遮蔽 SDK | 使用 `freight_mcp/` |
