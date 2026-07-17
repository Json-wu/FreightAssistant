# FreightAssistant — AI 跨国物流询价后端

**FreightAssistant** is an intelligent logistics quoting backend powered by the latest LLM technology, enabling 24/7 automatic responses to cross-border shipping and air freight price inquiries.

基于 **FastAPI + Instructor + OpenAI** 的智能物流询价系统。用户用自然语言描述发货需求，AI 负责提取结构化意图，**计费引擎** 根据真实价目表计算运费，最终输出分项报价说明。

当前价目数据以 **印度专线**（海派/空派 DDP 等）为主，数据源来自 `data/shipping_rates.xlsx`。

---

## 功能特性

- **结构化意图提取**：使用 Instructor 将自然语言解析为 `LogisticsIntent`（含每箱尺寸、实重、品类、邮编等）
- **真实计费，AI 不猜价**：价格由 `ShippingCalculator` 基于 `rates_config.json` 计算
- **印度专线规则**：体积重 `/5000`、比重 `1:200` 择大计费、海派分项报价、超大件判定
- **多方案对比**：同时返回海运/空运等多条路径，按总价排序供选择
- **分项报价格式化**：`format_quote_response` 输出 ①②③ 点位式业务报价单
- **全局异常处理**：AI 超时/限流等场景返回友好错误信息

---

## 技术栈

| 组件 | 用途 |
|------|------|
| FastAPI | 异步 Web 框架 |
| Instructor | LLM 结构化输出 |
| Pydantic v2 | 数据校验与 Settings |
| OpenAI SDK | 兼容 OpenAI / DeepSeek 等 API |
| Pandas + openpyxl | Excel 价目表转换 |

---

## 项目结构

```
FreightAssistant/
├── main.py                    # FastAPI 入口与 API 路由
├── requirements.txt
├── .env.example               # 环境变量模板
│
├── schemas/
│   ├── logistics.py           # LogisticsIntent、ShippingRateOption 等
│   ├── chat.py
│   ├── chat_session.py
│   └── rates_admin.py
│
├── services/
│   ├── logistics_service.py   # AI 意图提取 + 报价流程编排
│   ├── price_engine.py        # ShippingCalculator 印度专线计费
│   ├── ai_service.py
│   ├── chat_session_service.py
│   ├── rates_admin_service.py
│   └── remote_area_check.py
│
├── utils/
│   ├── config.py              # Pydantic Settings
│   ├── formatter.py           # 分项报价格式化输出
│   ├── dimension_parser.py    # 尺寸字符串正则补全（如 56X47X48cm）
│   └── exception_handlers.py  # 全局异常处理
│
├── static/
│   └── index.html             # Web 询价对话界面
│
├── data/
│   ├── shipping_rates.xlsx    # 原始价目表（Excel）
│   ├── rates_config.json      # AI 可检索的嵌套价目 JSON
│   └── country_rates.json     # 非印度专线简化费率（回退）
│
├── scripts/
│   └── convert_excel.py       # Excel → rates_config.json 转换脚本
│
├── docker-compose.yml         # 本地开发（本地 build）
├── Dockerfile
│
├── deploy/                    # 生产部署（GitHub Actions → ACR → 服务器）
│   ├── docker-compose.yml
│   ├── deploy.sh
│   └── README.md
│
└── tests/
    └── mock_cases.json        # AI 准确率基准测试集（3 个真实案例）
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
用户自然语言
    ↓
Instructor 提取 LogisticsIntent
    ↓
信息完整？ ──否──→ AI 追问（missing_info）
    │
   是
    ↓
ShippingCalculator 计算多条报价
    ↓
format_quote_response 生成分项说明
    ↓
返回 JSON + 格式化话术
```

---

## API 接口

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/health` | 健康检查 |
| POST | `/api/v1/quote` | **主入口**：询价（推荐） |
| POST | `/api/v1/logistics/quote` | 同上（兼容路由） |
| POST | `/api/v1/logistics/intent` | 仅提取意图，不报价 |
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

## 测试基准

`tests/mock_cases.json` 包含 3 个真实业务案例，每条记录：

- `user_input` — 用户原始输入
- `key_params` — 体积、实重、品类、邮编等关键参数
- `expected_billing_logic` — 预期计费逻辑说明

用于评估 AI 意图提取与计费引擎的准确率。

---

## 环境变量

| 变量 | 说明 | 默认值 |
|------|------|--------|
| `OPENAI_API_KEY` | API 密钥 | （必填） |
| `OPENAI_BASE_URL` | API 地址 | `https://api.openai.com/v1` |
| `OPENAI_MODEL` | 模型 | `gpt-4o-mini` |
| `OPENAI_TIMEOUT` | 超时（秒） | `30` |
| `LANGSMITH_TRACING` | 开启 LangSmith 追踪 | `false` |
| `LANGSMITH_API_KEY` | LangSmith API Key | （可选） |
| `LANGSMITH_PROJECT` | LangSmith 项目名 | `freight-assistant` |
| `DEBUG` | 开启 Swagger 文档 | `false` |
| `HOST` / `PORT` | 服务监听地址 | `0.0.0.0:8000` |

---

## LangSmith 监控

LLM 调用统一经 **LangChain**（`langchain-openai`）发起，并在 LangSmith 中记录完整询价链路：

| Trace 名称 | 说明 |
|------------|------|
| `处理逻辑` | 整条询价流程（`process_quote_request`） |
| `AI思考过程` | 意图提取后的规则补全、货类匹配、完整性校验 |
| `分析物流参数` | LLM 结构化提取（意图 / 邮编 / 对话） |

启用方式：在 `.env` 中设置 `LANGSMITH_TRACING=true` 与 `LANGSMITH_API_KEY`，重启服务后在 [LangSmith](https://smith.langchain.com) 查看 Trace。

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
