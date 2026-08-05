#!/usr/bin/env python3
"""将 tests/mock_cases.json 同步到 LangSmith Dataset（upsert）。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CASES = ROOT / "tests" / "mock_cases.json"
DEFAULT_DATASET = "freight-assistant-mock-cases"


def _load_cases(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as file:
        return json.load(file)


def _example_payload(case: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    case_id = str(case.get("case_id", ""))
    inputs = {
        "message": case.get("user_input", ""),
        "case_id": case_id,
        "scenario": case.get("scenario"),
    }
    outputs = {
        "key_params": case.get("key_params", {}),
        "expected_billing_logic": case.get("expected_billing_logic", ""),
    }
    metadata = {"case_id": case_id}
    return inputs, outputs, metadata


def sync_dataset(
    *,
    dataset_name: str,
    cases_path: Path,
    api_key: str,
    endpoint: str | None = None,
) -> None:
    from langsmith import Client

    payload = _load_cases(cases_path)
    cases = payload.get("cases", [])
    client_kwargs: dict[str, Any] = {"api_key": api_key}
    if endpoint:
        client_kwargs["api_url"] = endpoint
    client = Client(**client_kwargs)

    if client.has_dataset(dataset_name=dataset_name):
        dataset = client.read_dataset(dataset_name=dataset_name)
        print(f"使用已有 Dataset: {dataset_name} ({dataset.id})")
    else:
        dataset = client.create_dataset(
            dataset_name=dataset_name,
            description=payload.get("description", "FreightAssistant eval cases"),
        )
        print(f"已创建 Dataset: {dataset_name} ({dataset.id})")

    existing = list(client.list_examples(dataset_id=dataset.id))
    by_case_id: dict[str, Any] = {}
    for example in existing:
        meta = example.metadata or {}
        case_id = str(meta.get("case_id") or (example.inputs or {}).get("case_id") or "")
        if case_id:
            by_case_id[case_id] = example

    desired_ids: set[str] = set()
    created = 0
    updated = 0

    for case in cases:
        inputs, outputs, metadata = _example_payload(case)
        case_id = metadata["case_id"]
        if not case_id:
            continue
        desired_ids.add(case_id)
        existing_example = by_case_id.get(case_id)
        if existing_example is None:
            client.create_example(
                dataset_id=dataset.id,
                inputs=inputs,
                outputs=outputs,
                metadata=metadata,
            )
            created += 1
        else:
            client.update_example(
                example_id=existing_example.id,
                inputs=inputs,
                outputs=outputs,
                metadata=metadata,
            )
            updated += 1

    deleted = 0
    for case_id, example in by_case_id.items():
        if case_id not in desired_ids:
            client.delete_example(example.id)
            deleted += 1

    print(
        f"同步完成: created={created} updated={updated} deleted={deleted} "
        f"total_cases={len(desired_ids)}"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Sync mock cases to LangSmith dataset")
    parser.add_argument("--dataset", default=DEFAULT_DATASET)
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    parser.add_argument(
        "--sync",
        action="store_true",
        default=True,
        help="Upsert examples by case_id (default)",
    )
    args = parser.parse_args()

    from utils.config import get_settings

    settings = get_settings()
    if not settings.langsmith_api_key:
        raise SystemExit("需要配置 LANGSMITH_API_KEY")

    sync_dataset(
        dataset_name=args.dataset,
        cases_path=args.cases,
        api_key=settings.langsmith_api_key,
        endpoint=settings.langsmith_endpoint,
    )


if __name__ == "__main__":
    main()
