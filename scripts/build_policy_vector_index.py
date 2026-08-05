#!/usr/bin/env python3
"""构建政策语料向量索引（本地 JSON + 可选 Qdrant）。"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from services.policy_service import PolicyService
from services.vector_policy_index import VectorPolicyIndex
from utils.config import get_settings


async def main() -> None:
    settings = get_settings()
    service = PolicyService()
    index = VectorPolicyIndex(
        embeddings_path=Path(settings.policy_embeddings_path),
        qdrant_url=settings.qdrant_url,
        qdrant_collection=settings.qdrant_collection,
    )

    documents = []
    config_path = service._config_path  # noqa: SLF001
    with config_path.open(encoding="utf-8") as file:
        raw_docs = json.load(file).get("policy_corpus", [])
    from schemas.policy import PolicyDocument

    documents = [PolicyDocument.model_validate(item) for item in raw_docs]

    vectors = await index.embed_documents(documents, settings)
    index.save_local(vectors)
    print(f"已写入本地向量索引：{settings.policy_embeddings_path} ({len(vectors)} 条)")

    if settings.qdrant_url:
        await index.upsert_qdrant(documents, vectors)
        print(f"已同步 Qdrant：{settings.qdrant_url} / {settings.qdrant_collection}")


if __name__ == "__main__":
    asyncio.run(main())
