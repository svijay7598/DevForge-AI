# ADR-0005: Native LangChain providers, litellm for metadata

**Status:** Accepted · 2026-12-18

## Context

Agents need a LangChain `BaseChatModel` so that `.bind_tools()` and
`.with_structured_output()` work inside LangGraph. We also need unified cost
and capability metadata across six providers.

Three options:

1. **`ChatLiteLLM` everywhere.** One client for every provider, and litellm's
   cost data for free. But tool calling and JSON-schema handling route through
   a translation layer, and that is precisely where providers differ — Gemini
   accepts only a subset of JSON Schema, and Groq's `response_format` support
   varies by model.
2. **Native packages only.** Full provider fidelity, but we re-implement cost
   and capability metadata for every model ourselves.
3. **Both, with a clear split.**

Every DevForge agent depends on structured output. Taking abstraction risk at
exactly that point is the wrong trade.

## Decision

Option 3.

- **Call path:** native LangChain integrations — `langchain-groq`,
  `langchain-google-genai`, `langchain-openai`, `langchain-anthropic` —
  constructed via `init_chat_model("<provider>:<model>")`.
- **Metadata only:** `litellm.model_cost`, `get_model_info()` and
  `token_counter()`. litellm is a library here, not a request path.
- **Last resort:** `langchain-litellm` for a provider with no native package.

## Consequences

**Good.** Structured output and tool calling use each provider's best-supported
path. Cost metadata is maintained upstream rather than by us. A provider
without a native integration is still reachable.

**Bad.** Two dependency families instead of one. Provider-specific quirks
surface in our code rather than being hidden — which is honest, but it is
still work.

**To verify on first use.** The exact `init_chat_model` import path in
LangChain 1.7, and that Groq and Gemini each honour `.with_structured_output()`
for our agent schemas. Both get a per-provider contract test asserting a
trivial Pydantic schema round-trips. These are assumptions, not established
facts, and are marked as such.
