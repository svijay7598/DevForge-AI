# ADR-0006: pgvector in the primary database

**Status:** Accepted · 2026-12-18

## Context

The RAG layer needs vector similarity search. The usual options are a
dedicated vector database (Qdrant, Weaviate, Pinecone, Milvus) or pgvector
inside the PostgreSQL instance we already run.

## Decision

pgvector, in the same database as the relational data.

## Consequences

**Good.**

- A document, its chunks and its embeddings commit in **one transaction**. A
  separate vector store makes that impossible and introduces a reconciliation
  problem — orphaned vectors for deleted documents, or chunks with no vectors
  after a partial failure.
- Project and tenant scoping is an ordinary `WHERE` clause on an indexed
  column, applied *before* similarity. Metadata filtering in a separate store
  is usually weaker and sometimes post-hoc on top-k, which silently returns
  the wrong rows.
- One backup, one restore, one migration path, one set of credentials, one
  less service to run and secure.

**Bad.**

- pgvector at very large scale is slower than a purpose-built engine. HNSW
  index build time and memory are real constraints.
- Vector search competes with OLTP traffic for the same resources.

**Threshold for revisiting.** If a single project's chunk count or p95
retrieval latency exceeds what an HNSW index on this instance serves
comfortably, the first move is a read replica, and only then a dedicated
store. The retrieval interface lives behind `app/vectorstore/`, so that change
stays contained.

**Constraint this imposes.** The embedding column dimension is fixed at 768
for `all-mpnet-base-v2`. `EMBEDDING_DIM` is a single constant, and a startup
assertion fails loudly if the configured model disagrees — embeddings from
incompatible models must never mix in one index. Changing the embedding model
means a migration and a full re-index, by design.
