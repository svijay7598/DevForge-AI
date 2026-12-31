# Architecture Decision Records

One file per decision that carried a real trade-off. Format: context,
decision, consequences — including the bad ones.

| # | Decision | Status |
|---|---|---|
| [0001](0001-enforce-layering-with-import-linter.md) | Enforce layering with import-linter | Accepted |
| [0002](0002-uv-and-lockfile.md) | uv with a committed lockfile | Accepted |
| [0003](0003-taskiq-over-arq-and-celery.md) | taskiq as the background worker | Accepted |
| [0004](0004-no-hardcoded-model-ids-or-pricing.md) | No hardcoded model ids or pricing | Accepted |
| [0005](0005-native-langchain-providers-with-litellm-metadata.md) | Native LangChain providers, litellm for metadata | Accepted |
| [0006](0006-pgvector-in-the-primary-database.md) | pgvector in the primary database | Accepted |
| [0007](0007-refresh-token-rotation-and-storage.md) | Refresh token rotation, family revocation, and token storage | Accepted |
| [0008](0008-tenant-isolation-in-the-repository-layer.md) | Tenant isolation lives in the repository layer | Accepted |
| [0009](0009-page-fidelity-and-document-extraction.md) | Page numbers carry a stated fidelity | Accepted |
| [0010](0010-offline-embedding-backend.md) | Two embedding backends, with the offline one as the default | Accepted, amended |
| [0011](0011-character-chunking-with-page-spans.md) | Character windows that remember which pages they crossed | Accepted |
| [0012](0012-azure-openai-embeddings.md) | Azure OpenAI as a third embedding backend | Accepted |
| [0013](0013-rank-fusion-over-hybrid-retrieval-arms.md) | Rank fusion over three retrieval arms | Accepted, amended |
| [0014](0014-citation-support-is-checked.md) | A citation is checked, not assumed | Accepted |
| [0015](0015-owner-only-retrieval-diagnostics.md) | Retrieval explains itself, to the owner | Accepted |
| [0016](0016-a-requirement-is-grounded-or-unresolved.md) | A requirement is grounded, or it is unresolved | Accepted |
| [0017](0017-a-finding-is-anchored-or-it-is-not-a-finding.md) | A finding is anchored, or it is not a finding | Accepted |
