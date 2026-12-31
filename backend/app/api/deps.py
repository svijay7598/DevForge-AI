"""FastAPI dependencies.

This is where a bearer token becomes an :class:`AuthContext`. The membership
lookup happens on **every request** rather than trusting the role embedded in
the token: a token minted an hour ago may name a role the user no longer has,
and revocation that only takes effect at token expiry is not revocation.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import Depends, Header, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.requirements.analyst import AgentRequirementAnalyst
from app.agents.requirements.extractor import AgentRequirementExtractor
from app.core.config import Settings, get_settings
from app.core.exceptions import AuthenticationError, AuthorizationError
from app.core.security import TokenError, decode_access_token
from app.database.session import get_db
from app.models.enums import OrganizationRole
from app.models.identity import User
from app.rag.answering.generator import LangChainAnswerGenerator
from app.rag.embeddings.base import Embedder
from app.rag.embeddings.factory import get_embedder
from app.rag.retrieval.base import RetrievalExplainer, Retriever
from app.rag.retrieval.grading import HeuristicGrader
from app.rag.retrieval.llm_rerank import LlmReranker
from app.rag.retrieval.pipeline import HybridRetriever
from app.rag.retrieval.reformulate import CorpusReformulator
from app.rag.validation.llm_validate import LlmValidator
from app.rag.validation.overlap import OverlapValidator
from app.repositories.identity_repository import (
    OrganizationMemberRepository,
    UserRepository,
)
from app.schemas.analysis import RequirementAnalyst
from app.schemas.extraction import RequirementExtractor
from app.schemas.generation import AnswerGenerator, CitationValidator
from app.services.authorization import AuthContext
from app.storage.base import DocumentStorage
from app.storage.factory import get_document_storage
from app.vectorstore.lexical import PgLexicalStore
from app.vectorstore.pgvector import PgVectorStore

# auto_error=False so a missing header raises our own RFC 7807 problem rather
# than FastAPI's default JSON shape, which the frontend does not understand.
bearer_scheme = HTTPBearer(auto_error=False, description="JWT access token")

SessionDep = Annotated[AsyncSession, Depends(get_db)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


def get_correlation_id(request: Request) -> str | None:
    return getattr(request.state, "correlation_id", None)


CorrelationIdDep = Annotated[str | None, Depends(get_correlation_id)]


async def get_current_user(
    session: SessionDep,
    settings: SettingsDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)] = None,
) -> User:
    if credentials is None or not credentials.credentials:
        raise AuthenticationError("Authentication credentials were not supplied.")

    try:
        claims = decode_access_token(credentials.credentials, settings=settings)
    except TokenError as exc:
        raise AuthenticationError(str(exc)) from exc

    user = await UserRepository(session).get(claims.user_id)
    if user is None:
        raise AuthenticationError("Account no longer exists.")
    if not user.is_active:
        raise AuthenticationError("This account has been deactivated.")
    return user


CurrentUserDep = Annotated[User, Depends(get_current_user)]


async def get_auth_context(
    session: SessionDep,
    settings: SettingsDep,
    user: CurrentUserDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)] = None,
    x_organization_id: Annotated[
        str | None,
        Header(
            alias="X-Organization-ID",
            description="Act within this organization; defaults to the token's.",
        ),
    ] = None,
) -> AuthContext:
    """Resolve the caller against exactly one organization.

    The organization may be overridden per request via ``X-Organization-ID``,
    which is how a user who belongs to several switches between them. The
    override is still validated against real membership, so the header grants
    nothing on its own.
    """
    organization_id: uuid.UUID | None = None

    if x_organization_id:
        try:
            organization_id = uuid.UUID(x_organization_id)
        except ValueError as exc:
            raise AuthenticationError("X-Organization-ID is not a valid id.") from exc
    elif credentials is not None:
        try:
            organization_id = decode_access_token(
                credentials.credentials, settings=settings
            ).organization_id
        except TokenError as exc:
            raise AuthenticationError(str(exc)) from exc

    if organization_id is None:
        raise AuthorizationError("You do not belong to an organization. Create or join one first.")

    membership = await OrganizationMemberRepository(session).get_membership(
        user_id=user.id, organization_id=organization_id
    )
    if membership is None:
        # Deliberately 403, not 404: a 404 would reveal which organization ids
        # are real.
        raise AuthorizationError("You do not have access to this organization.")

    return AuthContext.build(
        user=user,
        organization_id=organization_id,
        organization_role=OrganizationRole(membership.role),
    )


AuthContextDep = Annotated[AuthContext, Depends(get_auth_context)]


StorageDep = Annotated[DocumentStorage, Depends(get_document_storage)]


async def get_sse_auth_context(
    session: SessionDep,
    settings: SettingsDep,
    access_token: Annotated[
        str | None,
        Query(
            alias="access_token",
            description="Access token, for EventSource clients that cannot set headers.",
        ),
    ] = None,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)] = None,
    x_organization_id: Annotated[str | None, Header(alias="X-Organization-ID")] = None,
) -> AuthContext:
    """Auth for server-sent event streams.

    The browser's ``EventSource`` cannot set an ``Authorization`` header, so
    a token in the query string is the only option for it. That is a real
    cost — query strings land in access logs and proxy logs — so it is
    accepted **only** on SSE routes, never on the general dependency, and the
    correlation middleware is the only thing that logs URLs here.

    A header still wins when one is present, so non-browser clients and the
    test suite never need to put a token in a URL.
    """
    if credentials is None and access_token:
        credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=access_token)

    user = await get_current_user(session, settings, credentials)
    return await get_auth_context(session, settings, user, credentials, x_organization_id)


SseAuthContextDep = Annotated[AuthContext, Depends(get_sse_auth_context)]


def get_answer_generator() -> AnswerGenerator:
    """The thing that actually calls a model.

    Injected from here rather than constructed inside
    :class:`~app.services.rag_service.RagService`, because the service layer
    is forbidden from importing ``app.llm`` at all (import contract C3).
    That is not a formality: it is what lets every authorisation, isolation
    and citation test in the suite run with no credentials and no network.
    """
    return LangChainAnswerGenerator()


EmbedderDep = Annotated[Embedder, Depends(get_embedder)]


def get_retriever(
    session: SessionDep,
    context: AuthContextDep,
    embedder: EmbedderDep,
    settings: SettingsDep,
) -> Retriever:
    """Assemble the retrieval pipeline for one request.

    Built here rather than inside :class:`~app.services.rag_service.RagService`
    for the same reason the answer generator is: the service decides who may
    ask and what is written down, never how passages are found. It also keeps
    the optional LLM reranker -- and with it ``app.llm`` -- out of the service
    layer's import graph entirely.

    The grader is given the same distance cut-off retrieval uses, so one
    number governs both "worth returning" and "worth being confident about".
    A deployment override wins over the embedder's own figure; see
    ``Embedder.max_distance`` for why there is no single global default.
    """
    return _build_retriever(session, context, embedder, settings)


def _build_retriever(
    session: AsyncSession,
    context: AuthContext,
    embedder: Embedder,
    settings: Settings,
) -> HybridRetriever:
    """The one place the pipeline is assembled.

    Returns the concrete class rather than a protocol so that both the
    answer path (which wants :class:`Retriever`) and the diagnostics probe
    (which wants :class:`RetrievalExplainer`) can be served from it without
    either assembling its own.
    """
    vectors = PgVectorStore(session, context.organization_id, settings=settings)
    lexical = PgLexicalStore(session, organization_id=context.organization_id, settings=settings)
    max_distance = (
        settings.retrieval_max_distance
        if settings.retrieval_max_distance is not None
        else embedder.max_distance
    )
    return HybridRetriever(
        vectors=vectors,
        lexical=lexical,
        embedder=embedder,
        grader=HeuristicGrader(max_distance=max_distance),
        reformulator=CorpusReformulator(lexical),
        # Off unless a deployment asks for it: every question would otherwise
        # cost a model call, and the suite would need credentials to run.
        reranker=LlmReranker(settings=settings) if settings.retrieval_llm_rerank else None,
        settings=settings,
    )


def get_retrieval_explainer(
    session: SessionDep,
    context: AuthContextDep,
    embedder: EmbedderDep,
    settings: SettingsDep,
) -> RetrievalExplainer:
    """The same pipeline the answer route gets, typed as the explainer.

    Both this and :func:`get_retriever` go through ``_build_retriever``, so
    the probe cannot end up configured differently from the thing it is
    meant to describe. A diagnostic reporting a reranker the answer path is
    not running would be worse than no diagnostic at all.
    """
    return _build_retriever(session, context, embedder, settings)


def get_citation_validator(settings: SettingsDep) -> CitationValidator | None:
    """Assemble the citation checker, if one is wanted.

    Returns ``None`` when checking is switched off, rather than a validator
    that always abstains. The service then skips the step entirely instead
    of writing an ``unchecked`` verdict on every citation, which would be a
    claim that something looked and could not tell.

    The model-assisted validator *wraps* the deterministic one rather than
    replacing it. That is what keeps a hostile passage from arguing away a
    missing figure: the arithmetic runs first and the model is only asked
    about what the arithmetic could not settle.
    """
    if not settings.citation_validation_enabled:
        return None
    overlap = OverlapValidator(settings=settings)
    if settings.citation_llm_validation:
        return LlmValidator(overlap, settings=settings)
    return overlap


def get_requirement_extractor() -> RequirementExtractor:
    """The thing that reads documents and proposes requirements.

    Injected from here for the reason the answer generator is: the service
    layer is forbidden from importing ``app.agents`` or ``app.llm`` at all
    (import contract C3). That is what lets the grounding check, the review
    state machine and every isolation test run with no credentials and no
    network -- the service is handed a protocol, and a ten-line fake
    satisfies it.

    The concrete extractor degrades on its own: with no credentials it runs
    the rule engine alone and says so on the run, rather than failing.
    """
    return AgentRequirementExtractor()


def get_requirement_analyst() -> RequirementAnalyst:
    """The thing that reads a requirement set and reports what is wrong with it.

    Injected from here for the same reason the extractor is: the service
    layer is forbidden from importing ``app.agents`` or ``app.llm`` at all
    (import contract C3). That is what lets the anchoring check, the review
    state machine and every isolation test run with no credentials and no
    network -- the service is handed a protocol, and a short fake satisfies
    it.

    Unlike extraction there is no rule engine behind this one. With no
    credentials the analyst says so on the run rather than reporting an
    empty, reassuring finding list.
    """
    return AgentRequirementAnalyst()


RetrieverDep = Annotated[Retriever, Depends(get_retriever)]
RetrievalExplainerDep = Annotated[RetrievalExplainer, Depends(get_retrieval_explainer)]
AnswerGeneratorDep = Annotated[AnswerGenerator, Depends(get_answer_generator)]
CitationValidatorDep = Annotated[CitationValidator | None, Depends(get_citation_validator)]
RequirementExtractorDep = Annotated[RequirementExtractor, Depends(get_requirement_extractor)]
RequirementAnalystDep = Annotated[RequirementAnalyst, Depends(get_requirement_analyst)]
