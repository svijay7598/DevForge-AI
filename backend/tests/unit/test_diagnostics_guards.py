"""The two guards the diagnostics surface rests on.

**It is owner-only.** The claim is made by a dict, so it is tested against
that dict rather than against a comment. If somebody adds ``RAG_INSPECT`` to
the admin set, this file says so.

**It cannot leak a credential.** The configuration endpoint is the one place
in the product whose whole job is to serialise settings, and ``Settings``
holds eight secrets. The guard below enumerates every ``SecretStr`` field by
*type* and asserts none of them can appear in a snapshot -- so it keeps
working for the secret somebody adds next quarter, which is the one a
hand-written list of names would miss.
"""

from __future__ import annotations

import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.models.enums import (
    ORG_ROLE_PERMISSIONS,
    OrganizationRole,
    Permission,
)
from app.schemas.diagnostics import PipelineSnapshot
from app.services.diagnostics_service import (
    SNIPPET_CHARS,
    DiagnosticsService,
    _observed_overlap,
    _snippet,
)


def secret_field_names() -> set[str]:
    """Every ``SecretStr`` field on ``Settings``, found by type."""
    return {name for name, field in Settings.model_fields.items() if field.annotation is SecretStr}


class TestOwnerOnly:
    def test_the_owner_may_inspect(self) -> None:
        assert Permission.RAG_INSPECT in ORG_ROLE_PERMISSIONS[OrganizationRole.OWNER]

    @pytest.mark.parametrize(
        "role",
        [OrganizationRole.ADMIN, OrganizationRole.MEMBER, OrganizationRole.VIEWER],
    )
    def test_nobody_else_may(self, role: OrganizationRole) -> None:
        assert Permission.RAG_INSPECT not in ORG_ROLE_PERMISSIONS[role]

    def test_an_admin_still_holds_the_ordinary_rag_permissions(self) -> None:
        """The denial is specific, not an admin losing retrieval access."""
        admin = ORG_ROLE_PERMISSIONS[OrganizationRole.ADMIN]
        assert Permission.RAG_READ in admin
        assert Permission.RAG_QUERY in admin


class TestNoSecretsEscape:
    def test_settings_really_does_hold_secrets(self) -> None:
        """Guard the guard: a typo that found nothing would pass silently."""
        names = secret_field_names()
        assert len(names) >= 8
        assert "azure_openai_api_key" in names
        assert "jwt_secret" in names

    def test_no_secret_field_name_appears_in_the_snapshot(self) -> None:
        snapshot = _snapshot_with_secrets_set()
        serialised = snapshot.model_dump()
        flat = _flatten(serialised)
        for name in secret_field_names():
            assert name not in flat, f"{name} reached the diagnostics snapshot"

    def test_no_secret_value_appears_in_the_snapshot(self) -> None:
        """The stronger claim: not the names, the values.

        A field renamed on the way out would pass the name check above and
        still leak. This one looks for the secret text itself.
        """
        snapshot = _snapshot_with_secrets_set()
        rendered = snapshot.model_dump_json()
        assert "super-secret-value" not in rendered

    def test_the_snapshot_still_reports_what_it_is_for(self) -> None:
        """An empty response would pass both leak tests and be useless."""
        snapshot = _snapshot_with_secrets_set()
        assert snapshot.chunking.size_chars > 0
        assert snapshot.retrieval.fusion_k > 0
        assert snapshot.embedding.dimensions > 0
        assert snapshot.chunking.break_candidates


class TestObservedOverlap:
    def test_a_clean_overlap_is_measured(self) -> None:
        assert _observed_overlap("the quick brown fox", "brown fox jumps") == len("brown fox")

    def test_no_overlap_reads_zero(self) -> None:
        assert _observed_overlap("alpha beta", "gamma delta") == 0

    def test_the_first_chunk_has_nothing_to_overlap(self) -> None:
        assert _observed_overlap("", "anything") == 0

    def test_it_reports_the_longest_shared_run(self) -> None:
        """A short coincidental match must not mask the real overlap."""
        previous = "...sentence one. sentence two."
        current = "sentence two. sentence three."
        assert _observed_overlap(previous, current) == len("sentence two.")

    def test_an_identical_pair_overlaps_entirely(self) -> None:
        assert _observed_overlap("same text", "same text") == len("same text")


class _Embedder:
    """A stand-in with the four properties the snapshot reads."""

    model_id = "azure-openai:text-embedding-3-small:768"
    dimension = 768
    carries_semantics = True
    max_distance = 0.6


class _Owner:
    """Just enough auth context to let ``pipeline()`` run.

    The permission check itself is covered above against the real matrix;
    here it would only be in the way.
    """

    def require(self, permission: Permission) -> None:
        return None


def _snapshot_with_secrets_set() -> PipelineSnapshot:
    """Build a snapshot from settings whose every secret is populated.

    Populated on purpose: a snapshot built from blank credentials would pass
    the value check without proving anything, because there would be
    nothing to find.

    The service is built with ``__new__`` because ``pipeline()`` is the one
    method that touches neither the session nor the explainer, and giving it
    a real database just to read a dataclass would make this a slower test
    that proved less.
    """
    settings = Settings().model_copy(
        update={name: SecretStr("super-secret-value") for name in secret_field_names()}
    )
    service = DiagnosticsService.__new__(DiagnosticsService)
    service.settings = settings
    service.context = _Owner()  # type: ignore[assignment]
    service.embedder = _Embedder()  # type: ignore[assignment]
    return service.pipeline()


def _flatten(value: object, prefix: str = "") -> set[str]:
    """Every key appearing anywhere in a nested mapping."""
    keys: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            keys.add(str(key))
            keys |= _flatten(item, prefix)
    elif isinstance(value, list):
        for item in value:
            keys |= _flatten(item, prefix)
    return keys


class TestSnippet:
    def test_a_short_passage_is_returned_whole(self) -> None:
        assert _snippet("REQ-010 The refund window.") == "REQ-010 The refund window."

    def test_whitespace_is_collapsed(self) -> None:
        """Chunk text carries the document's line breaks; a table row must not."""
        assert _snippet("REQ-010\n  The   refund\twindow.") == "REQ-010 The refund window."

    def test_a_long_passage_is_truncated_visibly(self) -> None:
        result = _snippet("word " * 200)

        assert result.endswith("…")
        assert len(result) <= SNIPPET_CHARS + 2

    def test_the_window_is_centred_on_the_matched_term(self) -> None:
        """The failure that motivated this: a term past the head of a chunk.

        Measured on the real corpus, ``REQ-010`` sits at character 550 of
        the chunk that matches it, so a head snippet omits the very term the
        reader searched for and a correct result reads like a wrong one.
        """
        text = (
            ("filler words here. " * 40) + "REQ-010 The refund window." + (" trailing words." * 40)
        )

        result = _snippet(text, "What does REQ-010 say?")

        assert "REQ-010" in result
        assert len(result) <= SNIPPET_CHARS + 2

    def test_it_falls_back_to_the_head_when_nothing_matches(self) -> None:
        text = "alpha beta gamma. " * 60

        result = _snippet(text, "completely unrelated terminology")

        assert result.startswith("alpha beta gamma")

    def test_no_query_still_gives_the_head(self) -> None:
        text = "alpha beta gamma. " * 60

        assert _snippet(text).startswith("alpha beta gamma")

    def test_a_leading_ellipsis_marks_a_centred_window(self) -> None:
        """So a reader knows the extract did not start at the beginning."""
        text = ("filler words here. " * 40) + "REQ-010 The refund window."

        result = _snippet(text, "REQ-010")

        assert result.startswith("…")


class TestEmbeddingIsReportedFromTheEmbedder:
    """The bug the first live run of this page caught.

    With ``EMBEDDING_BACKEND=azure-openai`` and no ``EMBEDDING_MODEL`` set,
    the setting still held the sentence-transformers default while the
    corpus was genuinely being embedded by Azure. A page that reported the
    setting would have named the wrong model to the one person most likely
    to act on it.
    """

    def test_the_live_model_wins_over_a_stale_setting(self) -> None:
        snapshot = _snapshot_with_secrets_set()

        assert snapshot.embedding.model == "azure-openai:text-embedding-3-small:768"
        assert snapshot.embedding.dimensions == 768

    def test_the_setting_is_still_shown_so_the_difference_is_visible(self) -> None:
        snapshot = _snapshot_with_secrets_set()

        # Carried, not hidden: an owner should be able to see that the
        # setting is being ignored rather than wonder why it has no effect.
        assert snapshot.embedding.configured_model == Settings().embedding_model
        assert snapshot.embedding.configured_model != snapshot.embedding.model

    def test_it_reports_whether_the_space_means_anything(self) -> None:
        snapshot = _snapshot_with_secrets_set()

        assert snapshot.embedding.semantic is True
        assert snapshot.embedding.max_distance == 0.6
