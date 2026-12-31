# Product Overview

## Vision

DevForge AI turns business and technical documentation into structured,
reviewable software deliverables. It is not a chat interface over an LLM; it
is a pipeline of specialised agents with explicit inputs, explicit outputs and
human approval gates.

## The problem

Translating a BRD or SRS into working software is slow, lossy and hard to
audit. Requirements get missed, ambiguities get resolved silently by whoever
happens to write the code, and nobody can trace a line of code back to the
sentence that justified it.

## What DevForge produces

From uploaded documents (PDF, DOCX, TXT, source files):

1. Structured business requirements
2. Functional and non-functional requirements
3. Requirement traceability
4. Gaps and ambiguities, with clarification questions
5. Risk analysis with severity and mitigations
6. Technical architecture
7. High- and low-level design
8. Database architecture and schemas
9. API specifications
10. Application source code
11. Unit and integration tests
12. Code review reports
13. Validation reports
14. Final documentation

## Principles

**The human stays in control.** Requirements, architecture and generated code
each pass an approval gate. The workflow pauses at these points using
LangGraph's `interrupt()` and resumes from a durable checkpoint.

**Unknown is a valid answer.** Agents are instructed and validated never to
invent a missing business requirement. Missing information is marked
`unresolved` or turned into a clarification question. A confident-sounding
fabrication is worse than an admitted gap.

**Every claim is traceable.** Extracted requirements carry their source
document and page. RAG answers carry citations. Generated code maps back to
approved requirements.

**Structured data, not prose, between agents.** Agents exchange validated
Pydantic models. Free-form text between agents is where meaning quietly dies.

**Generated code never runs on the host.** Validation happens in an isolated
sandbox with no network, capped CPU/memory/time and a non-privileged user.

## Personas

| Persona | Needs |
|---|---|
| **Business analyst** | Upload a BRD, review extracted requirements, answer clarification questions, approve |
| **Solution architect** | Review generated architecture and schemas, record decisions, approve or send back |
| **Developer** | Read generated code and review reports, understand which requirement each artefact serves |
| **Engineering manager** | Workflow progress, failure rates, token spend and cost |
| **Platform administrator** | Configure LLM providers, models, routing and limits; audit tool use |

## What success looks like

The first end-to-end milestone (Phase 4) is **reached**: upload an SRS PDF,
ask a question about it, and get an answer with correct citations including
the source page — with the retrieval scoped to that project and nothing else.

Two things about that sentence are deliberate. "Including the source page"
means the page *and* how much that page number can be trusted, because the
three formats we accept have three different relationships with the idea of a
page. And "scoped to that project" is a correctness property enforced in the
SQL, not an expectation of the retrieval layer: a second organisation asking
the same question of its own project retrieves nothing at all.

## Explicit non-goals

- Not a general-purpose chatbot.
- Not an autonomous system that ships code without review.
- Not a replacement for engineering judgement — it produces drafts for humans
  to accept, correct or reject.
