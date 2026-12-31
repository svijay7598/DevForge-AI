"""Checking that a cited passage supports the claim that cites it.

A separate package from ``app.rag.answering`` because it answers a different
question. Answering produces text; this judges text that already exists, and
it must be possible to run the judgement with a different implementation --
or none -- without touching how answers are made.
"""

from app.rag.validation.llm_validate import LlmValidator
from app.rag.validation.overlap import OverlapValidator, claims_by_ordinal

__all__ = ["LlmValidator", "OverlapValidator", "claims_by_ordinal"]
