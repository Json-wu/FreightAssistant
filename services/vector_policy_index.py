from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from schemas.policy import PolicyDocument
from utils.config import Settings, get_settings

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DEFAULT_EMBEDDINGS_PATH = DATA_DIR / "policy_embeddings.json"


class VectorPolicyIndex:
    """本地向量索引（JSON 持久化）；可选 Qdrant 远程后端。"""

    def __init__(
        self,
        embeddings_path: Path = DEFAULT_EMBEDDINGS_PATH,
        *,
        qdrant_url: str | None = None,
        qdrant_collection: str = "policy_corpus",
    ) -> None:
        self._embeddings_path = embeddings_path
        self._qdrant_url = qdrant_url
        self._qdrant_collection = qdrant_collection
        self._vectors: dict[str, list[float]] = {}
        self._load_local()

    @property
    def is_ready(self) -> bool:
        if self._qdrant_url:
            return True
        return bool(self._vectors)

    @property
    def backend(self) -> str:
        if self._qdrant_url:
            return "qdrant"
        return "local"

    def _load_local(self) -> None:
        if not self._embeddings_path.exists():
            self._vectors = {}
            return
        with self._embeddings_path.open(encoding="utf-8") as file:
            payload = json.load(file)
        raw_vectors = payload.get("vectors", {})
        self._vectors = {
            doc_id: [float(value) for value in vector]
            for doc_id, vector in raw_vectors.items()
            if isinstance(vector, list)
        }

    def save_local(self, vectors: dict[str, list[float]]) -> None:
        self._vectors = vectors
        self._embeddings_path.parent.mkdir(parents=True, exist_ok=True)
        with self._embeddings_path.open("w", encoding="utf-8") as file:
            json.dump({"vectors": vectors}, file, ensure_ascii=False)

    @staticmethod
    def cosine_similarity(left: list[float], right: list[float]) -> float:
        dot = sum(a * b for a, b in zip(left, right))
        norm_left = math.sqrt(sum(a * a for a in left))
        norm_right = math.sqrt(sum(b * b for b in right))
        if norm_left == 0 or norm_right == 0:
            return 0.0
        return dot / (norm_left * norm_right)

    async def embed_documents(
        self,
        documents: list[PolicyDocument],
        settings: Settings | None = None,
    ) -> dict[str, list[float]]:
        active_settings = settings or get_settings()
        texts = [
            f"{doc.title}\n{doc.content}\n{' '.join(doc.keywords)}"
            for doc in documents
        ]
        vectors_list = await _embed_texts(texts, active_settings)
        return {
            doc.doc_id: vector
            for doc, vector in zip(documents, vectors_list)
        }

    async def embed_query(
        self,
        query: str,
        settings: Settings | None = None,
    ) -> list[float]:
        active_settings = settings or get_settings()
        vectors = await _embed_texts([query], active_settings)
        return vectors[0]

    async def search(
        self,
        query: str,
        *,
        limit: int = 5,
        settings: Settings | None = None,
    ) -> list[tuple[str, float]]:
        if not self.is_ready:
            return []

        active_settings = settings or get_settings()
        query_vector = await self.embed_query(query, active_settings)

        if self._qdrant_url:
            return await self._search_qdrant(query_vector, limit=limit)

        scored = [
            (doc_id, self.cosine_similarity(query_vector, vector))
            for doc_id, vector in self._vectors.items()
        ]
        scored.sort(key=lambda item: item[1], reverse=True)
        return [(doc_id, score) for doc_id, score in scored[:limit] if score > 0.05]

    async def _search_qdrant(
        self,
        query_vector: list[float],
        *,
        limit: int,
    ) -> list[tuple[str, float]]:
        try:
            from qdrant_client import AsyncQdrantClient
        except ImportError as exc:
            raise RuntimeError("启用 Qdrant 需安装 qdrant-client") from exc

        client = AsyncQdrantClient(url=self._qdrant_url)
        try:
            hits = await client.search(
                collection_name=self._qdrant_collection,
                query_vector=query_vector,
                limit=limit,
            )
        finally:
            await client.close()

        results: list[tuple[str, float]] = []
        for hit in hits:
            payload: dict[str, Any] = hit.payload or {}
            doc_id = str(payload.get("doc_id") or hit.id)
            results.append((doc_id, float(hit.score)))
        return results

    async def upsert_qdrant(
        self,
        documents: list[PolicyDocument],
        vectors: dict[str, list[float]],
    ) -> None:
        if not self._qdrant_url:
            return

        try:
            from qdrant_client import AsyncQdrantClient
            from qdrant_client.models import Distance, PointStruct, VectorParams
        except ImportError as exc:
            raise RuntimeError("启用 Qdrant 需安装 qdrant-client") from exc

        vector_size = len(next(iter(vectors.values())))
        client = AsyncQdrantClient(url=self._qdrant_url)
        try:
            collections = await client.get_collections()
            names = {item.name for item in collections.collections}
            if self._qdrant_collection not in names:
                await client.create_collection(
                    collection_name=self._qdrant_collection,
                    vectors_config=VectorParams(size=vector_size, distance=Distance.COSINE),
                )

            points = [
                PointStruct(
                    id=index,
                    vector=vectors[doc.doc_id],
                    payload={
                        "doc_id": doc.doc_id,
                        "title": doc.title,
                        "category": doc.category,
                    },
                )
                for index, doc in enumerate(documents)
                if doc.doc_id in vectors
            ]
            await client.upsert(collection_name=self._qdrant_collection, points=points)
        finally:
            await client.close()


async def _embed_texts(texts: list[str], settings: Settings) -> list[list[float]]:
    from langchain_openai import OpenAIEmbeddings

    embeddings = OpenAIEmbeddings(
        api_key=settings.openai_api_key,
        base_url=settings.openai_base_url,
        model=settings.embedding_model,
    )
    return await embeddings.aembed_documents(texts)
