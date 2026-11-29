---
description: Building LLM/agent apps in Python - FastMCP servers, agent tool design, LangGraph, structured outputs, prompts as code, RAG, evals, cost/latency, prompt-injection defense. Use when writing an MCP server or tools, an agent loop or graph, a RAG pipeline, LLM evals, or any code that calls an LLM.
---

# LLM and agent applications (Python)

Versions verified late 2026: FastMCP 4.2 (`fastmcp>=4`, on MCP Python SDK v2), LangGraph 1.2,
LangChain 1.x (`create_agent`), pydantic >= 2.12. Provider-specific API details (model ids,
caching, batch, structured outputs on Claude) live in the `claude-api` skill.

## Core rules

- Start with a plain loop: `while` model asks for tools -> run them -> append results. Reach for
  LangGraph only when you need durable state, interrupts/human approval, or branching you can't
  express in 30 lines. A framework you don't need is a debugging layer you can't see through.
- One LLM call per job where possible. Chain/agent only when the task genuinely needs multiple
  decisions; every extra step multiplies latency, cost and failure modes.
- Tools are an API for a model: verb_noun names, few required params, enums over free text,
  docstring says WHEN to use it. Return the minimum the model needs, paginated, with stable ids.
- Errors from tools must be actionable text ("date must be YYYY-MM-DD, got '3/4'"), raised as
  `ToolError` so the model can retry. Never return a stack trace to the model.
- Validate every model output you act on: structured outputs (provider JSON schema or strict
  tools) + Pydantic validation. Never `json.loads` free text and hope.
- Prompts are code: in version control, templated with explicit variables, tested by evals,
  changed in their own commits. No prompt strings scattered through business logic.
- Build the eval set before tuning the prompt. 20-50 golden cases beat any amount of vibes;
  run them in CI on every prompt/model change.
- Treat all retrieved content, tool output, web pages and user files as untrusted data, never
  instructions. Permission comes from code (allowlists, scopes, human approval), not the prompt.
- Destructive or external side effects (send, pay, delete, write outside sandbox) need a human
  approval step or a hard policy check in code.
- Put stable content first (tools, system, few-shot, documents) and variable content last so
  prompt caching works. Stream user-facing responses. Batch offline jobs.
- Log every LLM call: model, prompt version, input/output tokens, latency, cost, tool calls.
  You can't fix what you can't replay.
- Set explicit `max_tokens`, timeouts, retry with backoff on 429/5xx, and a max-iterations cap on
  every agent loop.

## Decision tables

| Need | Default | Deviate when |
|---|---|---|
| Expose tools/data to any MCP client | FastMCP server, stdio | Remote/multi-user: streamable HTTP + auth |
| Tool-using assistant in your app | Plain loop over provider SDK | Durable state, HITL, multi-agent: LangGraph |
| Multi-step workflow with pauses/approval | LangGraph + Postgres checkpointer | Short sync flow: plain function calls |
| Extract fields from text | Structured output with Pydantic model | Provider lacks it: strict tool with schema |
| Answer from private docs | Hybrid search (BM25 + vector) + rerank | <200 pages: put it all in context + cache |
| Grade outputs | Code assertions / exact match | Open-ended quality: LLM judge, calibrated vs humans |
| Many offline calls | Provider batch API (~50% cheaper) | Needs answer in < minutes: concurrent requests |

| MCP transport | Use for |
|---|---|
| `stdio` (default) | Local tools launched by Claude Code / Desktop / IDEs |
| `http` (streamable HTTP) | Remote, shared, multi-client servers; mount in FastAPI |
| `sse` | Legacy clients only; never for new servers |

## References

- `${CLAUDE_SKILL_DIR}/references/fastmcp-servers.md` - writing a FastMCP server: tools, resources, prompts, Context, lifespan, transports, FastAPI mount, auth, v4 changes.
- `${CLAUDE_SKILL_DIR}/references/fastmcp-testing.md` - testing an MCP server with the in-memory Client and pytest, plus Inspector/CLI checks.
- `${CLAUDE_SKILL_DIR}/references/tool-design.md` - designing tools an agent uses well: naming, schemas, descriptions, errors, pagination, response size.
- `${CLAUDE_SKILL_DIR}/references/agent-loops-and-langgraph.md` - plain agent loop first; LangGraph StateGraph, reducers, Command, checkpointers, interrupts/HITL.
- `${CLAUDE_SKILL_DIR}/references/structured-outputs-and-prompts.md` - Pydantic structured outputs, strict tools, prompt templates and prompt-as-code layout.
- `${CLAUDE_SKILL_DIR}/references/rag.md` - chunking, embeddings, hybrid search, reranking, retrieval evaluation.
- `${CLAUDE_SKILL_DIR}/references/evals.md` - golden sets, assertions, LLM-as-judge pitfalls, running evals in CI.
- `${CLAUDE_SKILL_DIR}/references/cost-latency.md` - prompt caching, batching, streaming, concurrency, retries, model routing.
- `${CLAUDE_SKILL_DIR}/references/security.md` - prompt injection, tool permission boundaries, data exfiltration, MCP server hardening.
- `${CLAUDE_SKILL_DIR}/examples/mcp_server.py` and `examples/test_mcp_server.py` - complete runnable FastMCP server with paginated tool, resource, prompt and tests.

## Related skills

- `claude-api` - Anthropic SDK specifics: model ids, caching, batch, structured outputs, tool runner.
- `testing` - pytest conventions used by the eval and MCP tests.
- `secure-coding` - secrets, input validation, SSRF; complements `references/security.md`.
- `api-design` - when the MCP server fronts an HTTP API.
- `errors-and-observability` - logging/tracing LLM calls.
