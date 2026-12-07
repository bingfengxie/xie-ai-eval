"""Retrieval infrastructure: embeddings and local knowledge base."""

from .embeddings import (
    Embedder,
    HashingEmbedder,
    SentenceTransformerEmbedder,
    cosine_similarity,
    get_embedder,
)
from .knowledge import KnowledgeBase, KnowledgeDocument, build_knowledge_base

__all__ = [
    "Embedder",
    "HashingEmbedder",
    "KnowledgeBase",
    "KnowledgeDocument",
    "SentenceTransformerEmbedder",
    "build_knowledge_base",
    "cosine_similarity",
    "get_embedder",
]
