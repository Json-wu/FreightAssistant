"""Step 1 自测：policy_corpus 提取完整性。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "data" / "rates_config.json"


@pytest.fixture(scope="module")
def config() -> dict:
    assert CONFIG_PATH.exists(), "请先运行 python scripts/convert_excel.py"
    with CONFIG_PATH.open(encoding="utf-8") as file:
        return json.load(file)


def test_policy_corpus_exists(config: dict) -> None:
    corpus = config.get("policy_corpus", [])
    assert len(corpus) >= 50, f"政策文档过少: {len(corpus)}"


def test_policy_categories_coverage(config: dict) -> None:
    corpus = config["policy_corpus"]
    categories = {doc["category"] for doc in corpus}
    required = {"channel_guide", "packaging", "certification", "surcharge", "billing_rule", "delivery"}
    missing = required - categories
    assert not missing, f"缺少政策类别: {missing}"


def test_search_keywords_present(config: dict) -> None:
    corpus = config["policy_corpus"]
    all_text = " ".join(doc["content"] + doc["title"] for doc in corpus)
    assert "BIS" in all_text or "认证" in all_text
    assert "电池" in all_text or "包装" in all_text
    assert "附加费" in all_text or "附加" in all_text


def test_billing_rules_in_corpus(config: dict) -> None:
    billing = [d for d in config["policy_corpus"] if d["category"] == "billing_rule"]
    assert len(billing) >= 15
