"""A tiny local knowledge base used by RAG and agent tools.

This is deliberately file-backed and in-process: it is enough to validate the
platform end-to-end without external services.  The retrieval interface is the
only thing the rest of the system depends on, so a production deployment can
replace :class:`KnowledgeBase` with a vector database adapter.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

from ..domain import RetrievedDoc
from ..errors import ConfigError, TargetError
from .embeddings import Embedder, HashingEmbedder, cosine_similarity


class KnowledgeDocument(BaseModel):
    id: str
    text: str
    metadata: dict[str, Any] = Field(default_factory=dict)


def _load_rows(path: Path) -> list[Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise TargetError(f"cannot read knowledge base {path}: {exc}") from exc

    suffix = path.suffix.lower()
    try:
        if suffix in {".jsonl", ".ndjson"}:
            rows = [json.loads(line) for line in text.splitlines() if line.strip()]
        elif suffix == ".json":
            data = json.loads(text)
            rows = (
                data.get("documents", data.get("docs", data))
                if isinstance(data, dict)
                else data
            )
        else:
            data = yaml.safe_load(text)
            rows = (
                data.get("documents", data.get("docs", data))
                if isinstance(data, dict)
                else data
            )
    except (json.JSONDecodeError, yaml.YAMLError) as exc:
        raise TargetError(f"invalid knowledge base {path}: {exc}") from exc

    if not isinstance(rows, list) or not rows:
        raise TargetError(
            f"knowledge base {path} must contain a non-empty list of documents"
        )
    return rows


class KnowledgeBase:
    def __init__(
        self,
        documents: list[KnowledgeDocument],
        embedder: Embedder | None = None,
        *,
        min_score: float = 0.05,
    ) -> None:
        if not documents:
            raise TargetError("knowledge base has no documents")
        self.documents = documents
        self.embedder = embedder or HashingEmbedder(1024)
        self.min_score = min_score
        self._vectors = [
            self.embedder.embed(self._index_text(doc)) for doc in documents
        ]

    @staticmethod
    def _index_text(doc: KnowledgeDocument) -> str:
        title = doc.metadata.get("title")
        return f"{title} {doc.text}" if title else doc.text

    @classmethod
    def from_path(
        cls,
        path: str | Path,
        *,
        embedder: Embedder | None = None,
        min_score: float = 0.05,
    ) -> KnowledgeBase:
        kb_path = Path(path)
        if not kb_path.exists():
            raise TargetError(f"knowledge base not found: {kb_path}")
        documents: list[KnowledgeDocument] = []
        for index, row in enumerate(_load_rows(kb_path), start=1):
            if not isinstance(row, dict):
                raise TargetError(f"{kb_path}: document {index} is not an object")
            doc_id = row.get("id", row.get("doc_id", f"doc-{index}"))
            text = row.get("text", row.get("content"))
            if text is None:
                raise TargetError(
                    f"{kb_path}: document {index} has no text/content field"
                )
            metadata = row.get("metadata") or {}
            if not isinstance(metadata, dict):
                raise TargetError(
                    f"{kb_path}: document {index} metadata must be an object"
                )
            documents.append(
                KnowledgeDocument(id=str(doc_id), text=str(text), metadata=metadata)
            )
        return cls(documents, embedder=embedder, min_score=min_score)

    def search(
        self, query: str, top_k: int = 3, min_score: float | None = None
    ) -> list[RetrievedDoc]:
        if not query or not query.strip():
            return []
        threshold = self.min_score if min_score is None else min_score
        query_vector = self.embedder.embed(query)
        scored: list[tuple[float, KnowledgeDocument]] = []
        for document, vector in zip(self.documents, self._vectors):
            score = cosine_similarity(query_vector, vector)
            if score >= threshold:
                scored.append((score, document))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [
            RetrievedDoc(id=document.id, text=document.text, score=round(score, 6))
            for score, document in scored[:top_k]
        ]


def build_knowledge_base(
    path: str | Path,
    *,
    top_k: int = 3,
    min_score: float = 0.05,
    embedder_config: dict[str, Any] | None = None,
) -> KnowledgeBase:
    from .embeddings import get_embedder

    try:
        embedder = get_embedder(embedder_config)
    except ConfigError as exc:
        raise TargetError(str(exc)) from exc
    return KnowledgeBase.from_path(path, embedder=embedder, min_score=min_score)
