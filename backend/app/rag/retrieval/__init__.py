"""Agentic retrieval: hybrid search, grading, and a bounded retry loop.

Phase 4 retrieved once and lived with the result. This package adds the two
steps that make retrieval able to notice its own failures -- grade what came
back, and try again with a better query -- plus the provenance needed to
explain afterwards what it did.

The service layer depends only on the protocols in :mod:`.base`, which is
what keeps contract C3 (services stay free of AI concerns) true even though
an opt-in LLM reranker lives in here.
"""

from app.rag.retrieval.base import (
    FusedCandidate,
    GradedRetrieval,
    QueryReformulator,
    Reranker,
    RetrievalGrade,
    RetrievalGrader,
    RetrievalOutcome,
    Retriever,
)
from app.rag.retrieval.fusion import reciprocal_rank_fusion
from app.rag.retrieval.grading import HeuristicGrader, content_terms
from app.rag.retrieval.llm_rerank import LlmReranker
from app.rag.retrieval.pipeline import HybridRetriever
from app.rag.retrieval.reformulate import CorpusReformulator, strip_question_frame

__all__ = [
    "CorpusReformulator",
    "FusedCandidate",
    "GradedRetrieval",
    "HeuristicGrader",
    "HybridRetriever",
    "LlmReranker",
    "QueryReformulator",
    "Reranker",
    "RetrievalGrade",
    "RetrievalGrader",
    "RetrievalOutcome",
    "Retriever",
    "content_terms",
    "reciprocal_rank_fusion",
    "strip_question_frame",
]
