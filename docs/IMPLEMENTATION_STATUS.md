# FreightAssistant 实施状态

> 自动维护 · 每步自测通过后更新

| Step | 任务 | 状态 | 自测 | 完成时间 |
|------|------|------|------|----------|
| 0 | 技术设计文档 + 自检 | ✅ 完成 | 设计自检清单通过 | 2026-07-22 |
| 1 | Excel policy_corpus 提取 | ✅ 完成 | `pytest tests/test_policy_corpus.py` 4/4 | 2026-07-22 |
| 2 | PolicyService 混合检索 | ✅ 完成 | `pytest tests/test_policy_service.py` 5/5 | 2026-07-22 |
| 3 | Agent Tools 层 | ✅ 完成 | `pytest tests/test_quote_graph.py::test_agent_tools_*` | 2026-07-22 |
| 4 | QuoteGraph 状态机 | ✅ 完成 | `pytest tests/test_quote_graph.py` 4/4 | 2026-07-22 |
| 5 | 政策合规接入 quote 流程 | ✅ 完成 | 带电品 compliance + graph 集成 | 2026-07-22 |
| 6 | priority 方案筛选 | ✅ 完成 | `test_priority_expedited_prefers_express_lane` | 2026-07-22 |
| 7 | 运单预览 UI | ✅ 完成 | 前端 `#quotePreviewPanel` + API `quote_preview` | 2026-07-22 |
| 8 | 计费回归测试 | ✅ 完成 | `pytest tests/test_billing_regression.py` 3/3 | 2026-07-22 |
| 9 | LangGraph 正式图化 | ✅ 完成 | `services/langgraph_quote.py` + `USE_LANGGRAPH` | 2026-07-22 |
| 10 | +5kg 增量短路 | ✅ 完成 | `pytest tests/test_incremental_intent.py` | 2026-07-22 |
| 11 | 向量 RAG（混合检索） | ✅ 完成 | `VectorPolicyIndex` + build 脚本 | 2026-07-22 |
| 12 | MCP Server | ✅ 完成 | `freight_mcp/server.py` 三工具 | 2026-07-22 |
| 13 | 汇率 API Agent | ✅ 完成 | `ExchangeRateService` + AgentTools | 2026-07-22 |
| 14 | LangSmith Eval 数据集 | ✅ 完成 | `upload_langsmith_eval.py` upsert | 2026-07-22 |
| 15 | 发布前意图+计费 Eval 门禁 | ✅ 完成 | `run_langsmith_eval.py` + deploy job | 2026-08-05 |

## Phase 3 使用说明

### LangGraph
- 默认 `USE_LANGGRAPH=true`；关闭后回退线性 `stream_quote_graph` worker。

### 向量 RAG
```bash
# 需 OPENAI_API_KEY；可选 QDRANT_URL
python scripts/build_policy_vector_index.py
USE_VECTOR_POLICY_SEARCH=true uvicorn main:app --reload
```

### MCP Server
```bash
# 本地 stdio
PYTHONPATH=. python -m freight_mcp.server

# 线上随 Docker 部署（streamable-http :8001 /mcp）
# 服务器 .env 设置 MCP_AUTH_TOKEN，Nginx 反代 /mcp → 127.0.0.1:8001
```

### LangSmith Eval（发布门禁）
```bash
# 同步 Dataset
PYTHONPATH=. python3 scripts/upload_langsmith_eval.py

# 意图提取 + price_engine 计费回归（需 OPENAI_API_KEY + LANGSMITH_API_KEY）
PYTHONPATH=. python3 scripts/run_langsmith_eval.py

# 本地 evaluator 单测（不调 LLM）
PYTHONPATH=. pytest tests/test_intent_billing_evaluators.py -v
```

CI：`.github/workflows/deploy.yml` 中 `regression-eval` → 通过后才 `build-and-push`。

## 自测日志

### 全量回归 ✅
```bash
PYTHONPATH=. pytest tests/ -v
```

---

## 状态图例

- ✅ 已完成
- 🔄 进行中
- ⏳ 待开始
- ❌ 失败/阻塞
