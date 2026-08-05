from __future__ import annotations

import json
import math
import re
from collections import Counter
from pathlib import Path

from schemas.logistics import CargoValueType, LogisticsIntent
from schemas.policy import PolicyComplianceItem, PolicyDocument, PolicySearchResult
from utils.config import get_settings
from utils.intent_defaults import is_india_destination

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DEFAULT_CONFIG_PATH = DATA_DIR / "rates_config.json"

BATTERY_CARGO_TYPES = {CargoValueType.WITH_BATTERY, CargoValueType.PLUG_IN_NO_BATTERY}
BIS_KEYWORD_MAP: dict[str, list[str]] = {
    "cement": ["水泥"],
    "electric iron": ["电熨斗", "熨斗"],
    "room heaters": ["取暖器", "加热器"],
    "television": ["电视", "电视机"],
    "refrigerator": ["冰箱", "制冷"],
    "air conditioner": ["空调"],
    "microwave": ["微波炉"],
    "washing machine": ["洗衣机"],
}


class PolicyService:
    """混合检索 + 确定性合规校验（数据源：rates_config.policy_corpus）。"""

    def __init__(self, config_path: Path = DEFAULT_CONFIG_PATH) -> None:
        self._config_path = config_path
        self._documents: list[PolicyDocument] = []
        self._doc_freq: Counter[str] = Counter()
        self._doc_by_id: dict[str, PolicyDocument] = {}
        self._vector_index = None
        self._reload()

    def _reload(self) -> None:
        if not self._config_path.exists():
            self._documents = []
            self._doc_freq = Counter()
            return

        with self._config_path.open(encoding="utf-8") as file:
            config = json.load(file)

        raw_docs = config.get("policy_corpus", [])
        self._documents = [PolicyDocument.model_validate(item) for item in raw_docs]
        self._doc_by_id = {doc.doc_id: doc for doc in self._documents}
        self._vector_index = None

        freq: Counter[str] = Counter()
        for doc in self._documents:
            for token in self._tokenize(f"{doc.title} {doc.content} {' '.join(doc.keywords)}"):
                freq[token] += 1
        self._doc_freq = freq

    def reload(self) -> None:
        self._reload()

    @property
    def document_count(self) -> int:
        return len(self._documents)

    @staticmethod
    def _tokenize(text: str) -> list[str]:
        return re.findall(r"[\u4e00-\u9fff]{2,}|[a-zA-Z]{3,}|\d+", text.lower())

    def _score_document(self, doc: PolicyDocument, query_tokens: list[str]) -> float:
        if not query_tokens:
            return 0.0

        doc_text = f"{doc.title} {doc.content} {' '.join(doc.keywords)}".lower()
        doc_tokens = set(self._tokenize(doc_text))
        score = 0.0
        total_docs = max(len(self._documents), 1)

        for token in query_tokens:
            if token in doc_text:
                score += 2.0
            if token in doc_tokens:
                df = self._doc_freq.get(token, 0)
                idf = math.log((total_docs + 1) / (df + 1)) + 1.0
                score += idf

            for keyword in doc.keywords:
                if token in keyword.lower():
                    score += 1.5

        return score

    def _keyword_search(
        self,
        query: str,
        *,
        category: str | None = None,
        applies_to: str | None = None,
        limit: int = 5,
    ) -> list[PolicySearchResult]:
        query_tokens = self._tokenize(query)
        scored: list[tuple[float, PolicyDocument]] = []

        for doc in self._documents:
            if category and doc.category != category:
                continue
            if applies_to and applies_to not in doc.applies_to and "*" not in doc.applies_to:
                continue
            score = self._score_document(doc, query_tokens)
            if score > 0:
                scored.append((score, doc))

        scored.sort(key=lambda item: item[0], reverse=True)
        return [
            PolicySearchResult(
                doc_id=doc.doc_id,
                category=str(doc.category),
                title=doc.title,
                content=doc.content,
                score=round(score, 3),
                applies_to=doc.applies_to,
            )
            for score, doc in scored[:limit]
        ]

    def _get_vector_index(self):
        settings = get_settings()
        if not settings.use_vector_policy_search:
            return None
        if self._vector_index is None:
            from pathlib import Path

            from services.vector_policy_index import VectorPolicyIndex

            self._vector_index = VectorPolicyIndex(
                embeddings_path=Path(settings.policy_embeddings_path),
                qdrant_url=settings.qdrant_url,
                qdrant_collection=settings.qdrant_collection,
            )
        return self._vector_index

    async def _vector_search(
        self,
        query: str,
        *,
        category: str | None = None,
        applies_to: str | None = None,
        limit: int = 5,
    ) -> list[PolicySearchResult]:
        index = self._get_vector_index()
        if index is None or not index.is_ready:
            return []

        hits = await index.search(query, limit=limit * 3)
        results: list[PolicySearchResult] = []
        for doc_id, score in hits:
            doc = self._doc_by_id.get(doc_id)
            if doc is None:
                continue
            if category and doc.category != category:
                continue
            if applies_to and applies_to not in doc.applies_to and "*" not in doc.applies_to:
                continue
            results.append(
                PolicySearchResult(
                    doc_id=doc.doc_id,
                    category=str(doc.category),
                    title=doc.title,
                    content=doc.content,
                    score=round(score, 3),
                    applies_to=doc.applies_to,
                )
            )
            if len(results) >= limit:
                break
        return results

    @staticmethod
    def _merge_hybrid_results(
        keyword_results: list[PolicySearchResult],
        vector_results: list[PolicySearchResult],
        *,
        limit: int,
    ) -> list[PolicySearchResult]:
        merged: dict[str, PolicySearchResult] = {}
        max_keyword = max((item.score for item in keyword_results), default=1.0) or 1.0
        max_vector = max((item.score for item in vector_results), default=1.0) or 1.0

        for item in keyword_results:
            merged[item.doc_id] = item.model_copy(
                update={"score": round(0.4 * (item.score / max_keyword), 3)}
            )

        for item in vector_results:
            normalized = round(0.6 * (item.score / max_vector), 3)
            existing = merged.get(item.doc_id)
            if existing is None:
                merged[item.doc_id] = item.model_copy(update={"score": normalized})
            else:
                merged[item.doc_id] = existing.model_copy(
                    update={"score": round(existing.score + normalized, 3)}
                )

        ranked = sorted(merged.values(), key=lambda doc: doc.score, reverse=True)
        return ranked[:limit]

    def search(
        self,
        query: str,
        *,
        category: str | None = None,
        applies_to: str | None = None,
        limit: int = 5,
    ) -> list[PolicySearchResult]:
        return self._keyword_search(
            query,
            category=category,
            applies_to=applies_to,
            limit=limit,
        )

    async def search_async(
        self,
        query: str,
        *,
        category: str | None = None,
        applies_to: str | None = None,
        limit: int = 5,
    ) -> list[PolicySearchResult]:
        keyword_results = self._keyword_search(
            query,
            category=category,
            applies_to=applies_to,
            limit=limit,
        )
        vector_results = await self._vector_search(
            query,
            category=category,
            applies_to=applies_to,
            limit=limit,
        )
        if not vector_results:
            return keyword_results
        return self._merge_hybrid_results(
            keyword_results,
            vector_results,
            limit=limit,
        )

    def check_compliance(self, intent: LogisticsIntent) -> list[PolicyComplianceItem]:
        items: list[PolicyComplianceItem] = []

        cargo_name = (intent.cargo_name or "").lower()
        for bis_key, cn_aliases in BIS_KEYWORD_MAP.items():
            matched = any(alias in (intent.cargo_name or "") for alias in cn_aliases)
            matched = matched or bis_key in cargo_name
            if matched:
                hits = self.search(bis_key, category="certification", limit=2)
                items.append(
                    PolicyComplianceItem(
                        level="warning",
                        rule_id="bis_mandatory_certification",
                        message=f"「{intent.cargo_name}」可能属于印度 BIS 强制认证品类，请确认认证及涉证渠道。",
                        related_docs=[hit.doc_id for hit in hits],
                    )
                )
                break

        if intent.cargo_value_type in BATTERY_CARGO_TYPES or "电池" in (intent.cargo_name or ""):
            hits = self.search("电池 包装 报关", category="packaging", limit=3)
            items.append(
                PolicyComplianceItem(
                    level="info",
                    rule_id="battery_packaging_required",
                    message="带电/电池货物须遵守包装规范；超功率需危包证方可报关。",
                    related_docs=[hit.doc_id for hit in hits],
                )
            )

        for dim in intent.dimensions:
            if dim.weight_kg and dim.weight_kg > 100:
                items.append(
                    PolicyComplianceItem(
                        level="info",
                        rule_id="oversize_weight_piece",
                        message="单件实重超过 100KG，可能触发超大件附加费（+100 RMB/件）。",
                        related_docs=[],
                    )
                )
            for side in (dim.length_cm, dim.width_cm, dim.height_cm):
                if side > 150:
                    items.append(
                        PolicyComplianceItem(
                            level="info",
                            rule_id="oversize_dimension_piece",
                            message="单边超过 150CM，可能触发超大件附加费（+100 RMB/件）。",
                            related_docs=[],
                        )
                    )
                    break

        if is_india_destination(intent.destination) and not intent.postal_code:
            items.append(
                PolicyComplianceItem(
                    level="warning",
                    rule_id="missing_postal_code_india",
                    message="印度目的地缺少邮编，派送分区与偏远判定可能不准确。",
                    related_docs=[],
                )
            )

        if intent.sea_cargo_code:
            hits = self.search(intent.sea_cargo_code, category="cargo_note", limit=1)
            for hit in hits:
                items.append(
                    PolicyComplianceItem(
                        level="info",
                        rule_id=f"cargo_note_{intent.sea_cargo_code}",
                        message=hit.content[:200],
                        related_docs=[hit.doc_id],
                    )
                )

        return items

    def relevant_policies_for_intent(self, intent: LogisticsIntent, limit: int = 5) -> list[PolicySearchResult]:
        query_parts = [
            intent.cargo_name or "",
            intent.cargo_value_type.value if intent.cargo_value_type else "",
            intent.sea_cargo_code or "",
            intent.air_cargo_code or "",
            intent.destination or "",
        ]
        query = " ".join(part for part in query_parts if part)
        return self.search(query, limit=limit)
