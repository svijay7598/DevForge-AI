# Agent Design

## The contract every agent honours

| Element | Requirement |
|---|---|
| Responsibility | Exactly one, stated in a sentence |
| Input | A Pydantic model |
| Output | A Pydantic model, produced through `with_structured_output` |
| Prompt | A versioned `.md` file under `agents/prompts/`, loaded with `@lru_cache` |
| Model | Selected by **task role**, never by model name |
| Tools | An explicit allow-list; an agent cannot call what it was not granted |
| Failure | **Returned, not raised** |
| Telemetry | Tokens, cost, latency, provider and model actually used |

Two of those deserve emphasis.

**Failures are returned.** An agent returns `(result, transcript, error)`. One
specialist failing must escalate to a human, not abort a workflow that may
represent an hour of compute and several approved gates.

**Unknown is a first-class answer.** Agents are instructed and validated never
to invent a missing business requirement. Every output schema carries an
`unresolved` / `needs_clarification` channel. A fabricated requirement that
reads plausibly is the single most expensive failure this system can produce.

## Task roles

Routing is by role, so no agent hardcodes a provider:

| Role | Used by | Optimised for |
|---|---|---|
| `CLASSIFICATION` | requirement typing, query routing | cheapest |
| `EXTRACTION` | document and BRD extraction | cheap, high volume, strict JSON |
| `LONG_CONTEXT` | whole-SRS analysis | context window |
| `REASONING` | gap, risk, architecture | quality |
| `CODE_GENERATION` | code and tests | code strength |
| `CRITIQUE` | code review, validation, retrieval grading | precision |
| `EMBEDDING` | RAG ingestion | local, free, deterministic |

## The twelve agents

| # | Agent | Role | Reads | Produces |
|---|---|---|---|---|
| 1 | Document Extraction | `EXTRACTION` | uploaded file | normalised text, headings, tables, **page numbers** |
| 2 | BRD Extraction | `EXTRACTION` | normalised document | objectives, stakeholders, business rules, processes |
| 3 | Requirement Analysis | `CLASSIFICATION` | business requirements | classified FR/NFR, ids, dependencies, acceptance criteria |
| 4 | Requirement Resolution | `REASONING` | requirements + reference architecture | mapping to components, unresolved list |
| 5 | GAP Analysis | `REASONING` | all requirements | missing, ambiguous and conflicting items; clarification questions |
| 6 | Risk Analysis | `REASONING` | requirements + architecture | technical/business/security/performance risks, severity, mitigations |
| 7 | RAG Knowledge | `CLASSIFICATION` + `CRITIQUE` | project corpus | evidence with citations |
| 8 | Architecture Design | `REASONING` | approved requirements | components, stack, integration patterns, Mermaid, decisions |
| 9 | Database Design | `REASONING` | approved requirements | entities, tables, relationships, indexes, ER diagram, SQL |
| 10 | Code Generation | `CODE_GENERATION` | approved architecture | source, APIs, components, models, tests |
| 11 | Code Review | `CRITIQUE` | generated code | smells, security, performance, standards, corrections |
| 12 | Validation | `CRITIQUE` | every artefact | requirement coverage, schema and contract consistency, sandboxed test results |

Agents 1 and 2 are separate on purpose: extraction is mechanical and cheap,
interpretation is neither. Splitting them means a re-interpretation does not
re-parse a 300-page PDF.

## Agent loop

A shared bounded loop (`MAX_TOOL_STEPS`), prompt loaded from disk, tool calls
restricted to the allow-list, ending in a forced structured-output pass. The
bound matters: an agent that can loop indefinitely is an unbounded bill.

## Evaluation

Agent quality is measured by an eval harness against golden sets in
`datasets/eval/`, not by whether the API returned 200. Metrics with CI
thresholds: requirement extraction accuracy, citation rate, hallucination
resistance, retrieval relevance, routing correctness. The deterministic
subset — rule-layer checks with zero model calls — runs on every commit; the
model-in-the-loop suite runs nightly.
