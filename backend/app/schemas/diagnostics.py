"""Response shapes for the owner-only retrieval diagnostics.

**Every field here is written out by hand, on purpose.**

``Settings`` holds ``jwt_secret``, ``devforge_master_key`` and five provider
API keys. The convenient way to build a "show me the configuration" endpoint
is ``settings.model_dump()``, and the convenient way is the one that puts
every one of those secrets in a browser. Worse, it would do so *later* --
the dump written today leaks the credential somebody adds next quarter.

So the snapshot models below are an allowlist. A new setting is invisible
here until someone adds it deliberately, and
``tests/unit/test_diagnostics_schemas.py`` enumerates every ``SecretStr``
field on ``Settings`` by type and asserts none of their names ever appear in
a serialised snapshot. The guard is written against the type rather than
against a list of names, so it keeps working for secrets nobody has added
yet.
"""

from __future__ import annotations

import uuid

from pydantic import BaseModel, Field

from app.models.enums import PaginationFidelity

# --------------------------------------------------------------- config


class ChunkingSnapshot(BaseModel):
    """How documents are split, and by what rule."""

    size_chars: int
    overlap_chars: int
    min_chars: int
    #: Break points in order of preference, as the splitter tries them.
    break_candidates: list[str]
    #: How far back from a window edge a break may be taken, as a fraction
    #: of the chunk size.
    max_break_lookback: float
    strategy: str


class EmbeddingSnapshot(BaseModel):
    """What is embedding, taken from the embedder rather than the setting.

    These are not always the same thing, and the first live run of this page
    proved it: with ``EMBEDDING_BACKEND=azure-openai`` and no
    ``EMBEDDING_MODEL`` set, the *setting* still held the
    sentence-transformers default while the corpus was being embedded by
    ``azure-openai:text-embedding-3-small:768``. Reporting the setting would
    have told an owner the wrong model was in use -- exactly the class of
    lie this page exists to prevent.

    So ``model`` and ``dimensions`` come from the live embedder, and
    ``configured_model`` is carried beside them so a divergence is visible
    rather than hidden by whichever one was picked.
    """

    backend: str
    #: The embedder's own identifier -- the string written next to every
    #: vector and checked at query time.
    model: str
    #: The raw ``EMBEDDING_MODEL`` setting. Backends that name their own
    #: model ignore it, in which case this differs from ``model`` above.
    configured_model: str
    dimensions: int
    batch_size: int
    #: False for the deterministic stand-in backend, whose similarity does
    #: not reflect meaning.
    semantic: bool
    #: Cosine distance beyond which the embedder says a match is not worth
    #: returning. A property of the model, not a global knob.
    max_distance: float


class RetrievalSnapshot(BaseModel):
    hybrid_enabled: bool
    arms: list[str]
    top_k: int
    candidate_multiplier: int
    fusion_k: int
    fuzzy_min_similarity: float
    vocabulary_min_similarity: float
    max_attempts: int
    routing_enabled: bool
    lexical_arm_weight: float
    llm_rerank: bool
    #: ``None`` means the embedder's own figure is used rather than a
    #: deployment override.
    max_distance: float | None


class ValidationSnapshot(BaseModel):
    enabled: bool
    llm_validation: bool
    min_overlap: float


class PipelineSnapshot(BaseModel):
    """The configured pipeline, end to end."""

    chunking: ChunkingSnapshot
    embedding: EmbeddingSnapshot
    retrieval: RetrievalSnapshot
    validation: ValidationSnapshot


# ---------------------------------------------------------------- chunks


class ChunkInspection(BaseModel):
    chunk_index: int
    page_start: int
    page_end: int
    character_count: int
    embedding_model: str
    #: First 12 characters of the SHA-256. Enough to tell two chunks apart
    #: by eye; not the whole hash, which nothing here needs.
    content_hash_prefix: str
    text: str
    #: Characters this chunk shares with the previous one, measured from the
    #: stored text rather than read off the configured overlap. The two
    #: differ whenever the splitter took a break early, which is the thing
    #: worth seeing.
    overlap_with_previous: int


class DocumentChunkInspection(BaseModel):
    document_id: uuid.UUID
    filename: str
    pagination_fidelity: PaginationFidelity
    chunk_count: int
    #: What the configuration *said*, so a reader can compare it against the
    #: observed overlaps above without holding two screens in their head.
    configured_size_chars: int
    configured_overlap_chars: int
    chunks: list[ChunkInspection]


# ----------------------------------------------------------------- probe


class RetrievalProbeRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)


class ProbeHit(BaseModel):
    rank: int
    chunk_index: int
    document_id: uuid.UUID
    document_filename: str
    page_start: int
    page_end: int
    #: Cosine distance, for the vector arm only.
    distance: float | None
    #: The arm's own score on the arm's own scale: ``ts_rank_cd`` for
    #: keyword, ``word_similarity`` for fuzzy. Never comparable across arms.
    score: float | None
    snippet: str


class ProbeArm(BaseModel):
    arm: str
    #: True when the arm ran and returned nothing. Distinct from an arm that
    #: never ran, which is absent from the list entirely.
    abstained: bool
    hits: list[ProbeHit]


class ProbeFusedHit(BaseModel):
    rank: int
    chunk_index: int
    document_id: uuid.UUID
    document_filename: str
    fused_score: float
    #: Arm name -> that arm's rank. A missing arm did not return this chunk.
    ranks: dict[str, int]
    snippet: str


class ProbePass(BaseModel):
    query: str
    arms: list[ProbeArm]
    #: Empty when every arm counted equally.
    weights: dict[str, float]
    #: Empty when hybrid retrieval is off and no fusion ran.
    fused: list[ProbeFusedHit]


class RetrievalProbeResponse(BaseModel):
    question: str
    query_class: str | None
    strategy: str
    attempts: int
    grade: str
    grade_reason: str
    #: Present only when the retry ran *and* its rewrite was kept.
    kept_query: str
    passes: list[ProbePass]
