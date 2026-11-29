# Cost and latency

Measure first. Log input, output and cached tokens, latency (time to first token and total)
and cost for each call, broken down by feature and by prompt version. Most savings come from
three things: caching, model routing and sending fewer tokens.

## Levers, in order of payoff

| Lever | Typical effect | Notes |
|---|---|---|
| Prompt caching | Cached reads cost a fraction of base input price and speed up TTFT | Stable prefix first; see below |
| Right-size the model | Several-x cost difference between tiers | Route easy tasks to a small model; evals decide |
| Fewer input tokens | Linear | Trim tool outputs, paginate, fewer RAG chunks, shorter history |
| Fewer output tokens | Output is the expensive and slow part | Structured outputs, `max_tokens`, "answer in <= 3 sentences" |
| Batch API for offline work | ~50% cheaper, results within hours | Nightly classification, backfills, evals |
| Streaming | Same cost, much better perceived latency | All user-facing text |
| Concurrency | Wall-clock time drops | Semaphore-bounded `asyncio.gather` |
| App-level response cache | 100% saving on exact repeats | Key by (prompt version, model, normalized input) |

## Prompt caching (Anthropic specifics; other providers cache prefixes automatically)

- Caching is a prefix match over `tools` -> `system` -> `messages`. Anything that changes
  invalidates everything after it.
- Order content from most to least stable: tool definitions, system prompt, few-shot examples,
  large documents, conversation history, then the new user turn.
- Never interpolate timestamps, request ids, user names or random ordering into the system
  prompt or tools. Emit tools in a deterministic order (the MCP spec asks servers to as well).
- Use automatic caching (top-level `cache_control: {"type": "ephemeral"}`) or up to 4 explicit
  breakpoints placed on the last block that is identical across requests.
- The default TTL is 5 minutes and is refreshed on every hit. `"ttl": "1h"` costs more to write
  and suits traffic gaps between 5 and 60 minutes.
- Below a minimum prefix length (model-dependent, about 512-4096 tokens) caching silently does
  nothing.
- Verify it works: `usage.cache_read_input_tokens` should be greater than 0 on the second call.
  Alert if the hit rate drops after a deploy.
- Changing tools, the system prompt, the thinking config or `tool_choice` invalidates some or
  all of the cache. Keep those fixed per conversation.
- Exact multipliers and minimums change per model. Check the `claude-api` skill or the docs.

## Model routing

```python
def pick_model(task: str, text: str) -> str:
    # ponytail: static routing by task; add a classifier only if evals show it pays off
    if task in {"classify", "extract"} and len(text) < 20_000:
        return SMALL_MODEL
    return LARGE_MODEL
```

- Route on the task type, not on vibes. Prove the small model passes the same eval set first.
- Cascades (try the small model, escalate on low confidence or a failed validation) work when
  validation is cheap and reliable.
- Reasoning and extended-thinking budgets cost output tokens. Turn them on per task where evals
  show a gain, not globally.

## Streaming

```python
with client.messages.stream(model=MODEL, max_tokens=1024, messages=msgs) as stream:
    for text in stream.text_stream:
        send_to_client(text)          # SSE / websocket to the UI
    final = stream.get_final_message()  # usage, stop_reason
```

- For user-facing output, stream end to end: provider, then backend, then browser via SSE.
  Buffering anywhere in the chain (proxies, `gzip`, a framework response) kills the benefit.
- Validate structured output after the stream completes, or use partial parsing only for
  display.
- Use a long request timeout for streams and a separate idle timeout between chunks.

## Concurrency, rate limits, retries

```python
import asyncio
from anthropic import AsyncAnthropic

client = AsyncAnthropic(max_retries=4, timeout=60)   # SDK retries 429/5xx with backoff
sem = asyncio.Semaphore(16)                          # stay under your rate limit

async def classify(text: str):
    async with sem:
        return await client.messages.parse(model=MODEL, max_tokens=256, messages=[...], output_format=Label)

results = await asyncio.gather(*(classify(t) for t in texts), return_exceptions=True)
```

- Bound concurrency with a semaphore sized to your rate limits, because unbounded gather causes
  429 storms.
- Respect `retry-after`. The official SDKs already retry with exponential backoff. Don't wrap
  another retry loop around them without jitter and a cap.
- Make retried operations idempotent, especially tool side effects.
- Set `max_tokens` deliberately. Too low truncates the output (check `stop_reason ==
  "max_tokens"`), and too high hurts only when the model rambles.

## Batch processing

- Use the provider batch API for anything that doesn't need an answer within minutes: backfills,
  nightly enrichment, eval runs, bulk embeddings. It costs about half the price and has its own
  rate limits.
- Put a `custom_id` on each request that maps back to your row id. Results can arrive out of
  order.
- Batching and caching stack. Put shared instructions in a cached prefix.
- Write results idempotently (upsert by `custom_id`) so a re-run or partial failure is safe.

## Token hygiene

- Tool results: return summaries plus ids, paginate, truncate with markers (`tool-design.md`).
- Conversation history: summarize or drop old turns past a budget. Keep tool results only as
  long as they are needed, or use the provider's context-management features.
- RAG: rerank to 5-10 chunks instead of stuffing 40.
- Count tokens with the provider's token-counting endpoint before sending huge prompts. Don't
  estimate with `len(text) / 4` for budget enforcement.

## Budget guards

- Cap tokens or dollars per request, per user per day, and per agent run. Fail closed with a
  clear message.
- Alert on cost per feature per day, and on cache hit rate dropping below its baseline.

## Pitfalls

- A timestamp in the system prompt gives a 0% cache hit rate and full price on every call.
- Re-sending the full tool catalog (50 tools) on every call when 8 are relevant.
- Running evals and backfills on the synchronous API at full price.
- Streaming from the provider while the web framework buffers the whole response.
- Picking the biggest model "to be safe" without an eval showing the small one fails.

Sources:
- https://platform.claude.com/docs/en/build-with-claude/prompt-caching
- https://platform.claude.com/docs/en/build-with-claude/batch-processing
- https://platform.claude.com/docs/en/build-with-claude/streaming
- https://platform.claude.com/docs/en/build-with-claude/token-counting
- https://platform.openai.com/docs/guides/prompt-caching
- https://modelcontextprotocol.io/specification/2026-07-28/server/tools
