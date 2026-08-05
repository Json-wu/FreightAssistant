#!/usr/bin/env python3
"""运行 LangSmith 意图+计费回归评估；失败时 exit 1（发布门禁）。"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_DATASET = "freight-assistant-mock-cases"


def _load_upload_module() -> Any:
    path = ROOT / "scripts" / "upload_langsmith_eval.py"
    spec = importlib.util.spec_from_file_location("upload_langsmith_eval", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("无法加载 upload_langsmith_eval.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def _predict(inputs: dict[str, Any]) -> dict[str, Any]:
    from schemas.logistics import LogisticsIntent
    from services.llm_client import LangChainLLMClient
    from services.logistics_service import LogisticsService
    from services.price_engine import ShippingCalculator
    from utils.cargo_classifier import classify_cargo
    from utils.config import get_settings

    settings = get_settings()
    service = LogisticsService(settings, llm_client=LangChainLLMClient(settings))
    message = str(inputs.get("message") or "")
    intent: LogisticsIntent = await service.parse_logistics_intent(message)

    classified = classify_cargo(intent.cargo_name or "", intent.cargo_value_type)
    if not intent.sea_cargo_code:
        intent.sea_cargo_code = classified.sea_cargo_code
    if not intent.air_cargo_code:
        intent.air_cargo_code = classified.air_cargo_code

    calculator = ShippingCalculator()
    options = await calculator.get_best_rate_from_intent(intent)

    return {
        "intent": intent.model_dump(mode="json"),
        "resolved_cargo_codes": {
            "sea_cargo_code": intent.sea_cargo_code,
            "air_cargo_code": intent.air_cargo_code,
            "reason": classified.match_reason,
        },
        "quote_options": [
            {
                "cargo_code": opt.cargo_code,
                "transport": opt.transport,
                "total_fee": opt.total_fee,
                "chargeable_weight_kg": opt.chargeable_weight_kg,
                "main_fee": opt.main_fee,
                "delivery_fee": opt.delivery_fee,
                "currency": opt.currency,
            }
            for opt in options
        ],
    }


def _extract_score(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, dict) and "score" in value:
        try:
            return float(value["score"])
        except (TypeError, ValueError):
            return None
    return None


def _gate_passed(results: Any) -> tuple[bool, str]:
    from evals.intent_billing import REQUIRED_EVALUATOR_KEYS

    try:
        frame = results.to_pandas()
    except Exception as exc:  # noqa: BLE001
        return False, f"无法读取实验结果: {exc}"

    if frame is None or getattr(frame, "empty", True):
        return False, "实验结果为空"

    columns = list(frame.columns)
    score_cols = [
        col
        for col in columns
        if any(key in str(col) for key in REQUIRED_EVALUATOR_KEYS)
        and ("score" in str(col).lower() or str(col).startswith("feedback."))
    ]
    if not score_cols:
        for col in columns:
            col_l = str(col).lower()
            if "feedback" in col_l or col_l in REQUIRED_EVALUATOR_KEYS:
                score_cols.append(col)

    if not score_cols:
        return False, f"未找到 evaluator 分数字段，columns={columns}"

    failed: list[str] = []
    for col in score_cols:
        series = frame[col]
        for idx, value in series.items():
            score = _extract_score(value)
            if score is None:
                continue
            if score < 1.0:
                case_id = ""
                if "inputs.case_id" in frame.columns:
                    case_id = str(frame.loc[idx, "inputs.case_id"])
                elif "case_id" in frame.columns:
                    case_id = str(frame.loc[idx, "case_id"])
                failed.append(f"row={idx} case={case_id} {col}={score}")

    if "error" in frame.columns:
        for idx, value in frame["error"].items():
            if value is not None and str(value).strip() and str(value) != "nan":
                failed.append(f"row={idx} target_error={value}")

    if failed:
        return False, "失败项:\n" + "\n".join(failed[:20])
    return True, f"全部通过（检查列: {', '.join(map(str, score_cols))}）"


async def run_eval(
    *,
    dataset: str,
    experiment_prefix: str,
    max_concurrency: int,
    skip_sync: bool = False,
) -> int:
    from langsmith import aevaluate

    from evals.intent_billing import INTENT_BILLING_EVALUATORS
    from utils.config import get_settings
    from utils.langsmith_setup import configure_langsmith

    settings = get_settings()
    if not settings.langsmith_api_key:
        print("ERROR: 需要 LANGSMITH_API_KEY", file=sys.stderr)
        return 2
    if not settings.openai_api_key:
        print("ERROR: 需要 OPENAI_API_KEY", file=sys.stderr)
        return 2

    os.environ["LANGSMITH_API_KEY"] = settings.langsmith_api_key
    os.environ["LANGCHAIN_API_KEY"] = settings.langsmith_api_key
    if settings.langsmith_endpoint:
        os.environ["LANGSMITH_ENDPOINT"] = settings.langsmith_endpoint
    configure_langsmith(settings)

    if not skip_sync:
        upload = _load_upload_module()
        upload.sync_dataset(
            dataset_name=dataset,
            cases_path=ROOT / "tests" / "mock_cases.json",
            api_key=settings.langsmith_api_key,
            endpoint=settings.langsmith_endpoint,
        )
    else:
        print("跳过 Dataset 同步")

    print(f"开始评估 dataset={dataset} concurrency={max_concurrency}")
    results = await aevaluate(
        _predict,
        data=dataset,
        evaluators=INTENT_BILLING_EVALUATORS,
        experiment_prefix=experiment_prefix,
        max_concurrency=max_concurrency,
        metadata={
            "suite": "intent_billing_regression",
            "model": settings.openai_model,
        },
        blocking=True,
    )

    if hasattr(results, "wait"):
        wait_fn = results.wait
        maybe = wait_fn()
        if asyncio.iscoroutine(maybe):
            await maybe

    url = getattr(results, "url", None)
    if url:
        print(f"LangSmith Experiment: {url}")

    passed, detail = _gate_passed(results)
    print(detail)
    return 0 if passed else 1


def main() -> None:
    parser = argparse.ArgumentParser(description="Run LangSmith intent+billing regression")
    parser.add_argument("--dataset", default=DEFAULT_DATASET)
    parser.add_argument("--experiment-prefix", default="freight-intent-billing")
    parser.add_argument("--max-concurrency", type=int, default=2)
    parser.add_argument(
        "--skip-sync",
        action="store_true",
        help="不在运行前同步 Dataset（默认会 sync）",
    )
    args = parser.parse_args()
    raise SystemExit(
        asyncio.run(
            run_eval(
                dataset=args.dataset,
                experiment_prefix=args.experiment_prefix,
                max_concurrency=args.max_concurrency,
                skip_sync=args.skip_sync,
            )
        )
    )


if __name__ == "__main__":
    main()
