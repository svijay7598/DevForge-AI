"""Application configuration — the single source of truth for settings.

Hard rule, inherited from the ClaimFlow project and enforced by review:
**no other module reads ``os.environ`` directly.** Everything goes through
``get_settings()`` so that tests can swap configuration deterministically and
so secrets live in exactly one place.

Two pydantic-settings gotchas are handled here deliberately:

1. Nested ``BaseSettings`` classes do *not* inherit ``env_file`` from their
   parent. It must be declared on every settings class that needs it.
2. A ``list[str]`` field makes pydantic-settings attempt a JSON decode of the
   raw env value, so ``CORS_ORIGINS=a,b`` raises. ``NoDecode`` plus a
   ``mode="before"`` validator is the supported fix.
"""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any

from pydantic import Field, SecretStr, computed_field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# backend/app/core/config.py -> core -> app -> backend -> <repo root>
REPO_ROOT = Path(__file__).resolve().parents[3]
ENV_FILE = REPO_ROOT / ".env"


class AppEnv(StrEnum):
    DEVELOPMENT = "development"
    STAGING = "staging"
    PRODUCTION = "production"


class EmbeddingBackend(StrEnum):
    """Which implementation turns text into vectors.

    Chosen explicitly, never inferred. A deterministic stand-in that silently
    replaced the real model would produce retrieval results that look
    plausible and mean nothing — the worst possible failure for a system
    whose entire value is citing the right page.
    """

    #: The mandated local model. Free, no quota, no document content leaves
    #: the network. Requires `requirements-embeddings.txt` to be installed
    #: and the weights to be present.
    SENTENCE_TRANSFORMERS = "sentence-transformers"
    #: Azure OpenAI `text-embedding-3-small`, called over HTTPS. Real
    #: semantics without a model download, which is what makes it usable on
    #: a network that cannot reach huggingface.co. Unlike the two local
    #: backends it **sends chunk text off the machine** — see docs/adr/0012.
    AZURE_OPENAI = "azure-openai"
    #: Seeded hashing. Carries no semantics whatsoever — it exists so the
    #: stack boots, CI runs and the plumbing is testable with no model
    #: download. Refused in production by `validate_runtime_settings`.
    DETERMINISTIC = "deterministic"


class Settings(BaseSettings):
    """Root settings object. Instantiate via :func:`get_settings`."""

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ---- Application ----
    app_env: AppEnv = AppEnv.DEVELOPMENT
    app_name: str = "DevForge AI"
    log_level: str = "INFO"
    api_port: int = 8000

    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:4200"]
    )

    # ---- Database ----
    database_url: str = "postgresql+asyncpg://devforge:devforge@localhost:5433/devforge"

    # ---- Redis ----
    redis_url: str = "redis://localhost:6379/0"

    # ---- Security ----
    jwt_secret: SecretStr = SecretStr("")
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    refresh_token_expire_days: int = 14
    devforge_master_key: SecretStr = SecretStr("")

    # ---- LLM bootstrap credentials (seeded into llm_providers on first boot) ----
    groq_api_key: SecretStr = SecretStr("")
    gemini_api_key: SecretStr = SecretStr("")
    openai_api_key: SecretStr = SecretStr("")
    anthropic_api_key: SecretStr = SecretStr("")
    azure_openai_api_key: SecretStr = SecretStr("")
    azure_openai_endpoint: str = ""
    azure_openai_deployment: str = ""
    azure_openai_api_version: str = ""

    llm_default_provider: str = "mock"
    llm_request_timeout_seconds: float = 60.0
    llm_max_retries: int = 2

    #: Role -> model identifier, in LangChain's ``provider:model`` form, e.g.
    #: ``LLM_ROLE_MODELS={"rag_answer": "google_genai:gemini-2.5-flash"}``.
    #:
    #: Empty by default, and deliberately so. No model ID is written in
    #: Python anywhere in this codebase (ADR-0006): provider model names
    #: change and get retired on their own schedule, and a literal in a
    #: module is a literal nobody updates. A role with no entry here falls
    #: back to ``llm_default_model``, and failing that to the mock provider,
    #: which is what lets the platform boot with no credentials at all.
    llm_role_models: dict[str, str] = Field(default_factory=dict)
    llm_default_model: str = ""
    llm_temperature: float = 0.1

    #: Optional hard ceiling on output tokens, across every role. ``0``
    #: means unset, which is the default: each role's own budget in
    #: ``app/llm/roles.py`` governs.
    #:
    #: It used to default to 1536, and because it is applied as a ``min()``
    #: that silently overrode five of the seven role budgets -- code
    #: generation asked for 8192 and got 1536. The symptom was not an error
    #: but a truncated reply: Gemini returned ``finish_reason: MAX_TOKENS``
    #: mid-string and the extraction agent reported "the reply was not valid
    #: JSON", which is true and tells nobody what happened. A cost guard is
    #: worth having, but as something an operator switches on, not as a
    #: default that makes the role table decorative.
    llm_max_output_tokens: int = 0

    # ---- Embeddings ----
    embedding_backend: EmbeddingBackend = EmbeddingBackend.DETERMINISTIC
    embedding_model: str = "sentence-transformers/all-mpnet-base-v2"
    #: Must equal the dimension of the pgvector column. A startup check makes
    #: a mismatch fatal rather than letting two incompatible vector spaces
    #: mix in one index, which would corrupt every distance silently.
    embedding_dim: int = 768
    #: Where model weights are cached. Set so a container can bake them into
    #: the image rather than download on first request.
    embedding_cache_dir: str = ""
    #: Texts per forward pass during ingestion. Also the number of inputs
    #: sent per request by the Azure backend.
    embedding_batch_size: int = 16

    # ---- Azure OpenAI embeddings (EMBEDDING_BACKEND=azure-openai) ----
    # `azure_openai_endpoint` and `azure_openai_api_key` above are shared with
    # the chat path on purpose: one Azure resource normally serves both a chat
    # and an embedding deployment behind the same key. Only what genuinely
    # differs per deployment is repeated here.
    #
    #: The *deployment* name chosen in Azure, which is not the model name.
    #: Deliberately absent from the embedder's `model_id`: deployment names
    #: differ per environment, and putting one into corpus identity would
    #: partition the same vectors between dev and prod.
    azure_openai_embedding_deployment: str = ""
    #: Which model the deployment serves. This *is* part of corpus identity.
    azure_openai_embedding_model: str = "text-embedding-3-small"
    #: Separate from `azure_openai_api_version`, which the chat path owns and
    #: defaults to empty. The `dimensions` parameter — what lets a 1536-wide
    #: model fill a vector(768) column — needs this GA version or later, so it
    #: cannot be left to whatever chat happens to be pinned at.
    azure_openai_embedding_api_version: str = "2024-10-21"
    azure_openai_embedding_timeout_seconds: float = 30.0

    # ---- Chunking ----
    #: Target characters per chunk, not tokens. The real token count needs
    #: the model's own tokenizer, which is not available when the
    #: deterministic backend is in use; the chunker asks the embedder for a
    #: length function and falls back to characters. See docs/adr/0011.
    chunk_size_chars: int = 1200
    chunk_overlap_chars: int = 150
    #: Chunks shorter than this are dropped. A three-word fragment left over
    #: from a page break retrieves noisily and cites nothing useful.
    chunk_min_chars: int = 80

    # ---- Retrieval ----
    retrieval_top_k: int = 6
    #: Prior turns replayed into the prompt. Small on purpose: a long
    #: history crowds out the retrieved passages, and the passages are what
    #: the answer has to be grounded in.
    rag_history_turns: int = 6
    #: How many candidates each arm may return before fusion and trimming.
    #: Larger than the final ``top_k`` on purpose: fusion can only promote a
    #: chunk some arm already surfaced, so each arm has to reach further down
    #: than the answer it feeds.
    retrieval_candidate_multiplier: int = 4

    # ---- Hybrid retrieval (Phase 5) ----
    #: Run the keyword and fuzzy arms alongside the vector search and fuse
    #: the three by rank. Switching this off falls back to Phase 4 behaviour
    #: exactly, which is the escape hatch if hybrid ever misbehaves against a
    #: particular corpus.
    retrieval_hybrid_enabled: bool = True
    #: Reciprocal Rank Fusion's damping constant. 60 is the value from the
    #: original Cormack et al. paper and the one every implementation uses;
    #: it is exposed for tuning, not because a better number is known.
    #: Larger flattens the contribution of rank, smaller sharpens it.
    retrieval_fusion_k: int = 60
    #: ``word_similarity`` floor for the fuzzy arm. 0.4 measured as the point
    #: that still catches a one-character typo ("sytem" scores 0.737 against
    #: text containing "system") without admitting unrelated text.
    retrieval_fuzzy_min_similarity: float = 0.4
    #: ``similarity`` floor when looking for a corpus word to repair a typo
    #: to. Measured, not guessed: Postgres scores ``similarity('sytem',
    #: 'system')`` at **0.444**, so anything above that cannot fix the single
    #: transposed character that motivated the whole feature. 0.4 leaves a
    #: little margin below it.
    #:
    #: A low floor is safer here than it looks, because a replacement is only
    #: ever considered for a word the corpus does *not* contain -- a word that
    #: is present matches itself at 1.0 and is left alone.
    retrieval_vocabulary_min_similarity: float = 0.4
    #: How many times retrieval may run for one question. 2 means: one
    #: honest attempt, and one more with a reformulated query if the first
    #: graded badly. Unbounded retrying would turn a bad question into a
    #: long wait and a worse answer.
    retrieval_max_attempts: int = 2
    #: Reorder fused candidates with a model call. Off by default: every
    #: question would otherwise cost money and the suite would need
    #: credentials. Quality knob, not a correctness one.
    retrieval_llm_rerank: bool = False
    #: Let the shape of a question decide which arm counts most. On by
    #: default because it is free -- the classification is a regular
    #: expression, not a model call. Turning it off restores Phase 5a's
    #: uniform weighting exactly.
    retrieval_routing_enabled: bool = True
    #: How much more the keyword arm counts when a question asks for exact
    #: characters (``REQ-010``, or a quoted phrase).
    #:
    #: Measured, not chosen. At 1.0 the arms tie exactly on "What does
    #: REQ-010 say?" -- both candidates score 0.03227 -- and chunk UUID
    #: decides the answer. At 1.5 the chunk that actually contains REQ-010
    #: scores 0.04046 against 0.04020 and wins on merit. Any value above 1
    #: breaks the tie; 1.5 does it without letting one arm overrule the
    #: other two on questions the classifier gets wrong.
    retrieval_lexical_arm_weight: float = 1.5
    #: Check that a cited passage actually supports the sentence citing it.
    #: Deterministic and free, so on by default.
    citation_validation_enabled: bool = True
    #: Ask a model whether the passage entails the claim. Off by default,
    #: same reasoning as the reranker: a second call per answer, and the
    #: suite would need credentials.
    citation_llm_validation: bool = False
    #: Fraction of a claim's content terms that must appear in its passage
    #: before the claim counts as supported. Below this the verdict is
    #: *unchecked*, never *unsupported* -- a wrong warning on a correct
    #: answer costs more than a missing one, because a reader who sees one
    #: false alarm stops believing the rest.
    citation_support_min_overlap: float = 0.5
    #: Cosine distance above which a match is not worth citing. Distance, not
    #: similarity: 0 is identical, 2 is opposite.
    #: Override for the embedder's own distance cut-off. ``None`` means
    #: "use whatever the active embedder says", which is almost always
    #: right: the threshold is a property of the vector space, not of the
    #: deployment. Set it only when tuning against a measured corpus.
    retrieval_max_distance: float | None = None
    #: pgvector 0.8+ iterative scan. Without it an HNSW search that also has
    #: a WHERE clause can return fewer rows than asked for, because the
    #: filter is applied as the index is walked. Recall, not correctness —
    #: the WHERE clause is what keeps tenants apart either way.
    hnsw_ef_search: int = 100
    hnsw_iterative_scan: str = "relaxed_order"

    # ---- Optional external search ----
    serper_api_key: SecretStr = SecretStr("")
    enable_web_search: bool = False

    # ---- Observability ----
    langfuse_public_key: SecretStr = SecretStr("")
    langfuse_secret_key: SecretStr = SecretStr("")
    langfuse_host: str = ""
    otel_exporter_otlp_endpoint: str = ""

    # ---- Uploads ----
    max_upload_size_mb: int = 50
    upload_storage_path: str = "./storage/documents"

    # ---------------------------------------------------------------- validators
    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_cors_origins(cls, value: Any) -> Any:
        """Accept ``a,b,c`` as well as a real list, but never attempt JSON."""
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("retrieval_max_distance", mode="before")
    @classmethod
    def _blank_distance_means_default(cls, value: Any) -> Any:
        """Treat an empty ``RETRIEVAL_MAX_DISTANCE=`` as "not set".

        Environment files carry empty values all the time — a commented-out
        setting that got uncommented, a deployment template with a blank
        placeholder. Refusing to boot on one would be a confusing way to
        die, and the field already has a meaningful absent state: use the
        embedder's own threshold.
        """
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("log_level", mode="before")
    @classmethod
    def _normalise_log_level(cls, value: Any) -> Any:
        if isinstance(value, str):
            upper = value.upper()
            allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
            if upper not in allowed:
                raise ValueError(f"log_level must be one of {sorted(allowed)}, got {value!r}")
            return upper
        return value

    # ---------------------------------------------------------------- derived
    @computed_field  # type: ignore[prop-decorator]
    @property
    def is_production(self) -> bool:
        return self.app_env is AppEnv.PRODUCTION

    @computed_field  # type: ignore[prop-decorator]
    @property
    def sync_database_url(self) -> str:
        """Alembic and other sync tooling need the psycopg driver, not asyncpg."""
        return self.database_url.replace("+asyncpg", "")

    @computed_field  # type: ignore[prop-decorator]
    @property
    def max_upload_size_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024

    def configured_llm_providers(self) -> list[str]:
        """Providers that have a usable bootstrap credential.

        The mock provider is always available, which is what lets the whole
        platform boot — and CI run — with no credentials at all.
        """
        candidates = {
            "groq": self.groq_api_key,
            "gemini": self.gemini_api_key,
            "openai": self.openai_api_key,
            "anthropic": self.anthropic_api_key,
            "azure_openai": self.azure_openai_api_key,
        }
        live = [name for name, key in candidates.items() if key.get_secret_value().strip()]
        return ["mock", *live]


@lru_cache
def get_settings() -> Settings:
    """Process-wide cached settings singleton."""
    return Settings()


MIN_SECRET_BYTES = 32


class ConfigurationError(RuntimeError):
    """Raised at startup when a deployment is unsafely configured."""


def validate_runtime_settings(settings: Settings) -> list[str]:
    """Check deployment-critical settings.

    Returns a list of problems. In production the caller refuses to start; in
    development they are logged as warnings so a new contributor is not
    blocked by a missing secret on their first `make dev`.

    HS256 with a key shorter than the hash output does not provide the
    security the algorithm claims (RFC 7518 §3.2), which is why length is
    checked and not merely presence.
    """
    problems: list[str] = []

    jwt_secret = settings.jwt_secret.get_secret_value()
    if not jwt_secret:
        problems.append("JWT_SECRET is not set; authentication cannot work.")
    elif len(jwt_secret.encode("utf-8")) < MIN_SECRET_BYTES:
        problems.append(
            f"JWT_SECRET is shorter than {MIN_SECRET_BYTES} bytes, which is below "
            "the minimum for HS256. Generate one with: "
            'python -c "import secrets; print(secrets.token_urlsafe(64))"'
        )

    if settings.is_production:
        if not settings.devforge_master_key.get_secret_value():
            problems.append(
                "DEVFORGE_MASTER_KEY is not set; provider credentials cannot be encrypted at rest."
            )
        if "*" in settings.cors_origins:
            problems.append("CORS_ORIGINS must not be '*' in production.")
        if settings.embedding_backend is EmbeddingBackend.DETERMINISTIC:
            problems.append(
                "EMBEDDING_BACKEND is 'deterministic', which produces vectors with no "
                "semantic meaning. Retrieval would return confident, irrelevant "
                "citations. Use 'sentence-transformers' (install "
                "requirements-embeddings.txt) or 'azure-openai'."
            )

    # Checked in *every* environment, not just production: a backend selected
    # without its credentials has no degraded mode. Falling back to another
    # embedder would silently change the vector space, and starting anyway
    # would fail on the first chunk ingested rather than here, where the
    # message can name the setting that is missing.
    if settings.embedding_backend is EmbeddingBackend.AZURE_OPENAI:
        missing = [
            name
            for name, value in (
                ("AZURE_OPENAI_ENDPOINT", settings.azure_openai_endpoint),
                ("AZURE_OPENAI_API_KEY", settings.azure_openai_api_key.get_secret_value()),
                (
                    "AZURE_OPENAI_EMBEDDING_DEPLOYMENT",
                    settings.azure_openai_embedding_deployment,
                ),
            )
            if not value.strip()
        ]
        if missing:
            problems.append(
                f"EMBEDDING_BACKEND is 'azure-openai' but {', '.join(missing)} "
                "is not set. Embedding would fail on the first document."
            )

    if settings.chunk_overlap_chars >= settings.chunk_size_chars:
        # Overlap at or beyond the chunk size means each chunk restarts at or
        # before the previous one did, so the chunker never advances.
        problems.append(
            f"CHUNK_OVERLAP_CHARS ({settings.chunk_overlap_chars}) must be smaller than "
            f"CHUNK_SIZE_CHARS ({settings.chunk_size_chars})."
        )

    return problems
