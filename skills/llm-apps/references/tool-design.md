# Designing tools for agents

A tool definition is a prompt. The model sees only the name, the description and the input
schema, then reads whatever you return. Design for a smart reader that has no context, a limited
attention budget, and pays for every token you send back.

## 1. Model tasks, not endpoints

Bad: a 1:1 mirror of a REST API. To answer "what did Ana order last week?" the model has to
chain three calls and join the results in its head.

```python
list_users()            # returns 5,000 users
list_orders(user_id)    # returns every order ever
get_order_items(order_id)
```

Good: one tool per user intent, with the joins and filtering done in code.

```python
search_orders(customer: str, since: date | None = None, status: Status | None = None, limit: int = 20)
get_order(order_id: str)          # full detail, items included
```

Rules:
- Aim for 5-15 well-chosen tools per agent. Selection accuracy drops as the tool count grows. Split
  big surfaces into separate servers or toggle them by tags.
- Merge tools that are always called together. Split a tool whose parameters change meaning based
  on a `mode` flag.
- Give each tool a clear job. Two tools that overlap (`find_customer` and `search_users`) make the
  model guess.

## 2. Names

- Use `verb_noun` in snake_case: `search_orders`, `get_order`, `create_invoice`, `cancel_subscription`.
- Name the domain when several servers are loaded. `jira_search_issues` beats `search`.
- Keep verbs consistent across the set. `search_*` returns many summaries and is paginated,
  `get_*` returns one item by id, and `create_/update_/delete_*` mutate.
- Never name tools `run`, `execute`, `query` or `do_action`. Generic tools invite misuse and make
  permission boundaries impossible.

## 3. Descriptions (the docstring)

Answer three questions in 1-4 sentences: what the tool does, when to use it instead of the
alternatives, and what it returns and what usually comes next.

```python
@mcp.tool
def search_orders(...):
    """Search a customer's orders by email or name, newest first.
    Use this to find order ids; it returns summaries only (id, date, total, status).
    Call get_order(order_id) for line items. Dates are in the store's timezone (UTC-6)."""
```

- Write down the non-obvious facts: units, timezone, id formats, side effects, rate limits and
  cost ("slow: ~10 s", "sends an email to the customer").
- Leave out implementation detail ("uses SQLAlchemy") and filler ("This powerful tool...").
- Treat a description change like a code change: run the tool-selection eval afterwards.

## 4. Input schema: small, typed, constrained

| Do | Instead of | Why |
|---|---|---|
| `status: Literal["open","closed"]` | `status: str` | An enum appears in the schema, so there is no guessing. |
| `limit: Annotated[int, Field(ge=1, le=50)] = 20` | `limit: int` | Bounds are enforced before your code runs. |
| `since: date` | `since: str` | Validated ISO format. |
| 1-4 required params, the rest defaulted | 10 required params | The model fills fewer fields wrongly. |
| Flat primitives | Deeply nested objects | Nested args are where models hallucinate structure. |
| `customer_email` | `q` | The name documents the expected value. |
| Server-side identity via `Depends()` | `user_id` parameter | The model must not choose whose data it sees. |

- Accept the identifiers the model actually has. If users say "the Lopez account", accept a name
  and resolve it in code, or provide a search tool that returns the id.
- Accept flexible but unambiguous input and normalize it in code: trim whitespace, lower-case
  emails, accept `"2026-03-04"` and `"2026-03-04T00:00:00Z"` for a date.
- Default to the safest choice: `dry_run=True` for bulk mutations, and the smallest useful page.

## 5. Output: minimum useful, stable, paginated

```python
class OrderSummary(BaseModel):
    id: str
    placed_at: date
    total: str            # "1,299.00 MXN": human-readable money, no float artifacts
    status: Status

class OrderPage(BaseModel):
    items: list[OrderSummary]
    next_cursor: str | None    # opaque; null when no more results
    total: int                 # lets the model decide whether to keep paging
```

- Return semantic fields, not raw rows. Drop internal ids, audit columns, blobs and HTML.
  Translate codes (`st=3`) into words (`"shipped"`).
- Keep stable ids in the output so the model can chain calls (`get_order(id)`).
- Paginate every list. Use `limit` plus an opaque `cursor`, a hard max page size, and a
  `next_cursor`/`total` hint. Never return unbounded lists. 50,000 rows will blow the context window
  or silently truncate.
- Cap text size. Truncate long fields with an explicit marker (`"... [truncated, 18,233 chars; use
  get_document(id, offset=...)]"`) so the model knows more exists and how to get it.
- Offer a `detail: Literal["summary","full"] = "summary"` switch when callers sometimes need
  everything.
- Prefer structured content (Pydantic models). A text summary is fine as well for clients that only
  show text.
- Be consistent. Every list tool returns the same page shape and every timestamp uses the same
  format and timezone.
- Budget the response. Claude Code caps a tool response at about 25k tokens by default. Aim far
  below that, since a typical page should be a few hundred to a few thousand tokens.

## 5b. State across calls: explicit handles

MCP (spec 2026-07-28) has no protocol-level session. If a workflow needs state, such as a cart, a
browser context or a draft, return an opaque handle from a `create_*` tool and require it on later
calls:

```python
@mcp.tool
def create_draft(title: str) -> dict:
    """Start an email draft. Drafts expire after 24 h of inactivity."""
    return {"draft_id": f"drf_{uuid4().hex}"}

@mcp.tool
def add_recipient(draft_id: str, email: str) -> dict:
    """Add a recipient to a draft created with create_draft."""
    draft = drafts.get_for_user(draft_id, user=current_user())   # authorize the handle on every call
    if draft is None:
        raise ToolError(f"Draft '{draft_id}' not found or expired; call create_draft again.")
    ...
```

Rules for handles: make them opaque and high-entropy, check authorization on every call (a
handle is a name, not a capability), state the lifetime in the description, and give a clear
error on expiry.

## 6. Errors the model can act on

The error message is the model's only chance to self-correct. Say what went wrong, what valid
input looks like, and what to call instead.

| Bad | Good |
|---|---|
| `Error 400` | `date must be YYYY-MM-DD; got '04/03'.` |
| `Not found` | `No order 'A-12'. Order ids look like 'ord_7f3k'; use search_orders(customer=...) to find them.` |
| `Traceback (most recent call last)...` | `The payments service timed out; retry in ~30 s or use get_order to check whether it went through.` |
| Silent empty list for a typo'd filter | `No customer matches 'jhon@'. Did you mean 'john@acme.com'?` |

- Raise `ToolError` (FastMCP) or return `is_error=True`, so the client marks it as an error.
- Tell the model about retryability: "safe to retry" vs "do not retry; already charged".
- Never put secrets, SQL, internal hostnames or stack traces in a model-visible error. Log those
  server-side with a correlation id and return the id.

## 7. Side effects and safety

- Mark tools honestly with annotations: `readOnlyHint`, `destructiveHint`, `idempotentHint` and
  `openWorldHint`. Clients use them to decide when to ask the user.
- Make mutations idempotent. Accept an `idempotency_key` or make the call naturally idempotent
  (`set_status(id, "closed")` rather than `toggle_status`). Agents retry.
- Split read and write tools so permission can be granted per tool. A `manage_orders(action=...)`
  tool cannot be half-allowed.
- Gate irreversible actions (payments, emails, deletes) behind human approval or a two-step
  `prepare_*` then `confirm_*(token)`.

## 8. Testing tool design

1. Unit and in-memory tests for the contract (`fastmcp-testing.md`).
2. A tool-selection eval: 20-50 realistic requests, each with an expected tool and key args. Run
   it on every name, description or schema change and track accuracy.
3. Read transcripts. Wrong-tool picks, invented parameters and repeated retries all point to a
   naming, description or error-message problem. Fix the tool, not the system prompt.

## Checklist

- [ ] Names are `verb_noun`, distinct and domain-prefixed if needed. No generic `run`/`query`.
- [ ] The description says what, when, and what comes next, plus units and side effects.
- [ ] 1-4 required params, enums for closed sets, bounds on numbers, and no identity params.
- [ ] Lists paginate with a capped `limit`. Long text is truncated with a marker.
- [ ] Output uses semantic fields and stable ids, with no raw rows or internal junk.
- [ ] Errors are actionable, safe and marked as errors.
- [ ] Read and write are split, destructive tools are flagged and gated, and mutations are
      idempotent.

Sources:
- https://www.anthropic.com/engineering/writing-tools-for-agents
- https://modelcontextprotocol.io/specification/2026-07-28/server/tools
- https://gofastmcp.com/docs/servers/tools.md
- https://platform.claude.com/docs/en/agents-and-tools/tool-use/implement-tool-use
