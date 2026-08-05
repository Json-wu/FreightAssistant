# FreightAssistant — AI 跨国物流询价后端

**FreightAssistant** is an intelligent logistics quoting backend powered by the latest LLM technology, enabling 24/7 automatic responses to cross-border shipping and air freight price inquiries.

基于 **FastAPI + LangChain + LangGraph** 的智能物流询价系统。用户用自然语言描述发货需求，AI 负责提取结构化意图，**计费引擎** 根据真实价目表计算运费，最终输出分项报价说明。

当前价目数据以 **印度专线**（海派/空派 DDP 等）为主，数据源来自 `data/shipping_rates.xlsx`。

---

## 功能特性

- **结构化意图提取**：LangChain structured output 将自然语言解析为 `LogisticsIntent`
- **真实计费，AI 不猜价**：价格由 `ShippingCalculator` 基于 `rates_config.json` 计算
- **LangGraph 编排**：询价状态机（政策校验 → 邮编/偏远 → 计费），支持 SSE 流式思考步骤
- **增量短路**：多轮仅改重量（如 `+5kg`）时跳过 LLM，直接重算
- **政策 RAG**：关键词 + 可选向量混合检索；合规提示接入报价流程
- **MCP Server**：对外暴露 `query_rate` / `search_policies` / `list_cargo_codes`
- **印度专线规则**：体积重 `/5000`、比重 `1:200` 择大计费、海派分项报价、超大件判定
- **多方案对比**：同时返回海运/空运等多条路径，按总价/优先级筛选
- **分项报价格式化**：输出 ①②③ 点位式业务报价单 + 运单预览

---

## 技术栈

| 组件 | 用途 |
|------|------|
| FastAPI | 异步 Web 框架 |
| LangChain + langchain-openai | LLM 结构化输出与 Tool Use |
| LangGraph | 询价状态机编排 |
| LangSmith | Trace / Eval 数据集 |
| Pydantic v2 | 数据校验与 Settings |
| MCP (MCPServer) | 实时查表协议 |
| Pandas + openpyxl | Excel 价目表转换 |

---

## 项目结构

```
FreightAssistant/
├── main.py                    # FastAPI 入口与 API 路由
├── freight_mcp/               # MCP Server（勿命名 mcp/，会遮蔽官方 SDK）
│   └── server.py
├── docs/
│   ├── TECH_DESIGN.md
│   └── IMPLEMENTATION_STATUS.md
│
├── schemas/                   # logistics / policy / quote_stream / thinking
├── services/
│   ├── logistics_service.py   # AI 意图提取 + 报价入口
│   ├── quote_graph.py         # 流式编排（LangGraph / 线性回退）
│   ├── langgraph_quote.py     # LangGraph StateGraph
│   ├── agent_tools.py         # 确定性工具层
│   ├── policy_service.py      # 政策检索 + 合规
│   ├── vector_policy_index.py # 向量索引（本地 JSON / Qdrant）
│   ├── price_engine.py        # ShippingCalculator（唯一定价）
│   ├── rate_query_service.py  # MCP/工具用查表
│   └── exchange_rate_service.py
│
├── scripts/
│   ├── convert_excel.py
│   ├── build_policy_vector_index.py
│   ├── upload_langsmith_eval.py   # Dataset upsert
│   └── run_langsmith_eval.py      # 发布前意图+计费门禁
├── evals/
│   └── intent_billing.py          # LangSmith evaluators
│
├── data/                      # rates_config.json + shipping_rates.xlsx
├── static/index.html
└── tests/
```

---

## 快速开始

### 1. 创建虚拟环境并安装依赖

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. 配置环境变量

```bash
cp .env.example .env
# 编辑 .env，填入 OPENAI_API_KEY
```

### 3.（可选）转换价目表

若更新了 `data/shipping_rates.xlsx`：

```bash
python scripts/convert_excel.py
# 输出 → data/rates_config.json
```

### 4. 启动服务

```bash
uvicorn main:app --reload
# 或
python main.py
```

开发模式下访问 Web 界面：http://localhost:8000/  
API 文档：http://localhost:8000/docs

### Docker 本地 / 生产部署

**本地开发**（本地构建镜像）：

```bash
cp .env.example .env
docker compose up -d --build
```

**生产环境**由 GitHub Actions 构建镜像推送 ACR，服务器只需 `deploy/` 下的 2 个文件 + `.env`。详见 [`deploy/README.md`](deploy/README.md)。

| 用途 | 本地地址 |
|------|------|
| Web 询价界面 | http://localhost:8000/ |
| 健康检查 | http://localhost:8000/health |

---

## 核心流程

```
用户自然语言（含 previous_intent 多轮）
    ↓
[+5kg?] ──是──→ 跳过 LLM，合并重量
    │否
    ↓
LangGraph: extract → policies → postal → remote → calculate
    ↓
信息完整？ ──否──→ AI 追问（missing_info）
    │是
    ↓
ShippingCalculator 计算多条报价（AI 不猜价）
    ↓
返回 JSON + 格式化话术 + quote_preview（SSE 可流式推送步骤）
```

---

## API 接口

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/health` | 健康检查 |
| POST | `/api/v1/quote` | **主入口**：询价 |
| POST | `/api/v1/quote/stream` | SSE 流式询价（思考步骤） |
| POST | `/api/v1/logistics/quote` | 同上（兼容路由） |
| POST | `/api/v1/logistics/intent` | 仅提取意图，不报价 |
| GET | `/api/v1/policies/search?q=` | 政策检索（调试） |
| POST | `/api/v1/chat` | 通用 AI 对话 |

### 询价示例

```bash
curl -X POST http://localhost:8000/api/v1/quote \
  -H "Content-Type: application/json" \
  -d '{"text": "深圳到印度Kolkata，羽毛球拍，10箱110KG 0.97CBM，单箱69*31*45cm 11KG，邮编700086"}'
```

### 响应字段

```json
{
  "success": true,
  "intent": { "origin": "深圳", "destination": "Kolkata", "total_weight": 110, ... },
  "quote": { "transport": "sea", "total_fee": 2425, "breakdown": { ... } },
  "quote_options": [ ... ],
  "message": "您好！已为您核算..."
}
```

---

## 数据模型：LogisticsIntent

| 字段 | 类型 | 说明 |
|------|------|------|
| `origin` | string | 出发地 |
| `destination` | string | 目的地 |
| `postal_code` | string | 邮编 |
| `cargo_name` | string | 品名 |
| `dimensions` | list | 每箱 `length_cm / width_cm / height_cm / count / weight_kg` |
| `total_weight` | float | 总实重 (kg) |
| `total_cbm` | float | 总方数 |
| `cargo_value_type` | enum | 普货 / 插电不含电池 / 带电 / 特种 / 液体 / 粉末 |
| `shipping_method_preference` | enum | 海派 / 空派 / 不限 |
| `missing_info` | list | 缺失的必要信息 |

---

## 印度专线计费规则

| 规则 | 公式/说明 |
|------|-----------|
| 体积重 | `Σ(长×宽×高 / 5000 × 箱数)` |
| 比重换算 | `CBM × 200` |
| 计费重（择大） | `max(实重, 体积重, 比重换算重)` |
| 海派总价 | `(运费单价 × 立方数) + (派送单价 × 计费重) + 超大件费` |
| 超大件 | 单件 > 100KG 或单边 > 150CM → +100 RMB/件 |
| 低消 | CBM 低消 0.5；派送低消 100 RMB/票 |

---

## 测试

```bash
PYTHONPATH=. pytest tests/ -v
```

`tests/mock_cases.json` 为业务基准案例。发布前门禁（意图提取 + 计费）：

```bash
# 同步 Dataset（upsert by case_id）
PYTHONPATH=. python3 scripts/upload_langsmith_eval.py --dataset freight-assistant-mock-cases

# 跑 LangSmith Eval（失败 exit 1）
PYTHONPATH=. python3 scripts/run_langsmith_eval.py \
  --dataset freight-assistant-mock-cases \
  --experiment-prefix local-intent-billing
```

push `main` 时 GitHub Actions 会先跑 `regression-eval`，失败则**不会** build/deploy。需配置 Secrets：`OPENAI_API_KEY`、`LANGSMITH_API_KEY`（可选 `OPENAI_BASE_URL` / `OPENAI_MODEL` / `LANGSMITH_ENDPOINT`）。实验结果在 [LangSmith](https://smith.langchain.com) Experiments 中查看。

---

## 环境变量

| 变量 | 说明 | 默认值 |
|------|------|--------|
| `OPENAI_API_KEY` | API 密钥 | （必填） |
| `OPENAI_BASE_URL` | API 地址 | `https://api.openai.com/v1` |
| `OPENAI_MODEL` | 模型 | `gpt-4o-mini` |
| `OPENAI_TIMEOUT` | 超时（秒） | `120` |
| `USE_QUOTE_GRAPH` | 启用工具编排 | `true` |
| `USE_LANGGRAPH` | 正式 LangGraph（`false` 回退线性） | `true` |
| `USE_VECTOR_POLICY_SEARCH` | 政策向量混合检索 | `false` |
| `EMBEDDING_MODEL` | 向量模型 | `text-embedding-3-small` |
| `QDRANT_URL` | 可选 Qdrant 地址 | （空=本地 JSON） |
| `LANGSMITH_TRACING` | 开启 LangSmith 追踪 | `false` |
| `LANGSMITH_API_KEY` | LangSmith API Key | （可选） |
| `LANGSMITH_PROJECT` | LangSmith 项目名 | `freight-assistant` |
| `HOST` / `PORT` | 服务监听地址 | `0.0.0.0:8000` |

---

## LangSmith 监控

| Trace 名称 | 说明 |
|------------|------|
| `处理逻辑` | 整条询价流程（QuoteGraph） |
| `AI思考过程` | 规则补全、货类匹配、完整性校验 |
| `分析物流参数` | LLM 结构化提取 |

`.env` 中设置 `LANGSMITH_TRACING=true` 与 `LANGSMITH_API_KEY` 后，在 [LangSmith](https://smith.langchain.com) 查看 Trace。

---

## Phase 3：MCP / 向量 RAG / Eval

详细设计见 [`docs/TECH_DESIGN.md`](docs/TECH_DESIGN.md)，状态见 [`docs/IMPLEMENTATION_STATUS.md`](docs/IMPLEMENTATION_STATUS.md)。

### MCP Server（线上 / 本地）

**线上（随 Docker 一起部署）**

推到 `main` 后 Actions 会启动两个容器：`app`（询价）+ `mcp`（`streamable-http`，本机 `127.0.0.1:8001`）。

1. 服务器 `.env` 设置 `MCP_AUTH_TOKEN=...`
2. Nginx 反代 `/mcp` → `127.0.0.1:8001`（见 `deploy/README.md`）
3. Cursor 配置：

```json
{
  "mcpServers": {
    "freight-assistant": {
      "url": "https://你的域名/mcp",
      "headers": {
        "Authorization": "Bearer <MCP_AUTH_TOKEN>"
      }
    }
  }
}
```

健康检查：`curl http://127.0.0.1:8001/health`

**本地 stdio（开发）**

```bash
PYTHONPATH=. python -m freight_mcp.server
# 或显式 HTTP：
MCP_AUTH_TOKEN=dev PYTHONPATH=. python -m freight_mcp.server --transport streamable-http
```

工具：`query_rate` · `search_policies` · `list_cargo_codes`

### 向量政策检索

```bash
python scripts/build_policy_vector_index.py   # 需 OPENAI_API_KEY
# .env: USE_VECTOR_POLICY_SEARCH=true
```

### 架构要点（v1.1 + Phase 3）

- **政策语料**：Excel → `policy_corpus`（131+ 条）
- **LangGraph**：默认 `USE_LANGGRAPH=true`；可回退线性 worker
- **运单预览**：PC 右侧「运单」Tab / `quote_preview`
- **汇率工具**：`AgentTools.get_exchange_rate`（Frankfurter）

政策检索调试：`GET /api/v1/policies/search?q=电池`

---

## 开发约定

- 全项目使用 **Type Hints** 与 **async/await**
- LLM 输出通过 **LangChain structured output**（Pydantic）结构化，禁止让 AI 直接生成价格
- 价格计算逻辑集中在 `services/price_engine.py`，与 AI 层解耦
- 详见项目根目录 `.cursorrules`

---

## License

FreightAssistant 用于智能物流询价与内部业务场景验证。

#uvicorn main:app --reload
