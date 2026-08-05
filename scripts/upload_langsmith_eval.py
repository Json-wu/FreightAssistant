#!/usr/bin/env python3
"""将 tests/mock_cases.json 上传到 LangSmith Dataset。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CASES = ROOT / "tests" / "mock_cases.json"


def main() -> None:
    parser = argparse.ArgumentParser(description="Upload mock cases to LangSmith dataset")
    parser.add_argument("--dataset", default="freight-assistant-mock-cases")
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    args = parser.parse_args()

    from langsmith import Client

    from utils.config import get_settings

    settings = get_settings()
    if not settings.langsmith_api_key:
        raise SystemExit("需要配置 LANGSMITH_API_KEY")

    with args.cases.open(encoding="utf-8") as file:
        payload = json.load(file)

    client = Client(api_key=settings.langsmith_api_key)
    dataset = client.create_dataset(
        dataset_name=args.dataset,
        description=payload.get("description", "FreightAssistant eval cases"),
    )

    for case in payload.get("cases", []):
        client.create_example(
            dataset_id=dataset.id,
            inputs={
                "message": case.get("user_input", ""),
                "case_id": case.get("case_id"),
                "scenario": case.get("scenario"),
            },
            outputs={
                "key_params": case.get("key_params", {}),
                "expected_billing_logic": case.get("expected_billing_logic", ""),
            },
        )

    print(f"已上传 {len(payload.get('cases', []))} 条样例到 Dataset: {args.dataset}")


if __name__ == "__main__":
    main()
