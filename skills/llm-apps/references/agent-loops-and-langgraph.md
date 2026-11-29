# Agent loops first, LangGraph when it earns its place

Verified with LangGraph 1.2.24 (Python >= 3.10). The LangGraph snippets below were executed.

## Ladder: pick the simplest shape that works

| Shape | Use when | Example |
|---|---|---|
| One call + structured output | The input fully determines the output | Extract invoice fields, classify a ticket |
| Fixed pipeline (plain functions) | Steps are known in advance | Retrieve -> answer -> cite-check |
| Router + specialized prompts | A few distinct input kinds | Route to "billing" / "tech" / "other" handlers |
| Plain tool loop | The model must decide which tools, how many times | Support agent with search/get/refund tools |
| LangGraph | You need persistence, pause/resume, HITL approval, branching/parallel fan-out, time travel | Multi-day approval workflow, long research jobs |

Don't use an agent when a pipeline works. A pipeline is cheaper, faster, testable and
deterministic.

## The plain tool loop (no framework)

This is provider SDK only. Here it uses the Anthropic SDK; see the `claude-api` skill for current
model ids and the built-in tool runner.

```python
import json
import os
from anthropic import Anthropic

client = Anthropic()
MODEL = os.environ["LLM_MODEL"]           # pin per environment; see claude-api skill for ids
MAX_TURNS = 10

TOOLS = [{
    "name": "search_orders",
    "description": "Find a customer's orders by email. Returns ids, dates, totals.",
    "input_schema": {
        "type": "object",
        "properties": {"email": {"type": "string"}, "limit": {"type": "integer", "maximum": 50}},
        "required": ["email"],
        "additionalProperties": False,
    },
    "strict": True,
}]
HANDLERS = {"search_orders": search_orders}        # name -> python callable


def run_agent(user_msg: str, system: str) -> str:
    messages = [{"role": "user", "content": user_msg}]
    for _ in range(MAX_TURNS):
        resp = client.messages.create(
            model=MODEL, max_tokens=2048, system=system, tools=TOOLS, messages=messages,
        )
        messages.append({"role": "assistant", "content": resp.content})
        if resp.stop_reason != "tool_use":
            return "".join(b.text for b in resp.content if b.type == "text")
        results = []
        for block in resp.content:
            if block.type != "tool_use":
                continue
            try:
                out = HANDLERS[block.name](**block.input)
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": json.dumps(out)})
            except ToolInputError as e:                     # expected, actionable
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": str(e), "is_error": True})
        messages.append({"role": "user", "content": results})
    raise RuntimeError(f"agent exceeded {MAX_TURNS} turns")
```

Rules for any loop:
- Cap the number of iterations, and also tokens or cost per run. Raise or return a partial result
  with a clear status when you hit the cap.
- Return tool errors to the model as `is_error` results so it can self-correct. Only unexpected
  exceptions should crash the loop, and those should be logged.
- Run independent tool calls from one turn concurrently (`asyncio.gather`) when they have no side
  effects.
- Persist `messages` if the run must survive restarts. Once you need that, plus resume and
  approvals, LangGraph starts paying for itself.
- Log each turn with the prompt version, token usage and tool names.

## LangGraph essentials

```bash
uv add langgraph                      # core
uv add langgraph-checkpoint-postgres  # durable checkpointer for prod
uv add langgraph-checkpoint-sqlite    # local dev persistence
```

### State, nodes, edges

```python
import operator
from typing import Annotated, Literal
from typing_extensions import TypedDict
from langgraph.graph import StateGraph, START, END


class State(TypedDict):
    request: str
    amount: int
    approved: bool | None
    log: Annotated[list[str], operator.add]   # reducer: updates are appended, not overwritten


def execute(state: State) -> dict:
    return {"log": ["executed" if state["approved"] else "rejected"]}   # return PARTIAL updates
```

- A node receives the state and returns a dict of changed keys only. Never mutate `state` in
  place.
- Keys without a reducer are overwritten. For lists that accumulate use `operator.add`, and for
  chat messages use `add_messages` (from `langgraph.graph.message`) or the prebuilt `MessagesState`.
- Keep state small and JSON-serializable. It is checkpointed at every super-step. Store large
  blobs elsewhere and keep only their ids in state.

### Routing: conditional edges or `Command`

```python
from dataclasses import dataclass
from langgraph.runtime import Runtime
from langgraph.types import Command


@dataclass
class Ctx:                       # run-scoped dependencies/config; not part of state
    max_amount: int


def classify(state: State, runtime: Runtime[Ctx]) -> Command[Literal["approve", "execute"]]:
    if state["amount"] > runtime.context.max_amount:
        return Command(goto="approve", update={"log": ["needs approval"]})
    return Command(goto="execute", update={"log": ["auto"], "approved": True})
```

- `Command(goto=..., update=...)` combines routing with a state update. Annotate the return type
  with `Command[Literal[...]]` so the graph knows the possible edges. Don't also add static edges
  out of the same node.
- `add_conditional_edges("node", router_fn, {"a": "node_a", "b": END})` is the alternative when
  routing is a pure function of state.
- Use `context_schema` and `Runtime[Ctx]` for dependencies such as the model name, a DB handle or a
  user id. These replaced the old `config_schema` / `config["configurable"]` hacks.
- Use `Send("node", payload)` from a conditional edge for map-reduce over a runtime-sized list.

### Human-in-the-loop with `interrupt`

```python
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import RetryPolicy, interrupt


def approve(state: State) -> dict:
    decision = interrupt({"question": f"Approve refund of {state['amount']}?"})  # JSON-serializable payload
    return {"approved": decision == "yes", "log": [f"human:{decision}"]}


builder = StateGraph(State, context_schema=Ctx)
builder.add_node("classify", classify)
builder.add_node("approve", approve)
builder.add_node("execute", execute, retry_policy=RetryPolicy(max_attempts=3))
builder.add_edge(START, "classify")
builder.add_edge("approve", "execute")
builder.add_edge("execute", END)
graph = builder.compile(checkpointer=InMemorySaver())

cfg = {"configurable": {"thread_id": "refund-123"}}
out = graph.invoke({"request": "r", "amount": 500, "log": []}, cfg, context=Ctx(max_amount=100), version="v2")
out.interrupts[0].value            # {'question': 'Approve refund of 500?'} -> show to a human

out = graph.invoke(Command(resume="yes"), cfg, context=Ctx(max_amount=100), version="v2")
out.value["log"]                   # ['needs approval', 'human:yes', 'executed']
```

Interrupt rules:
- A checkpointer and a `thread_id` are required. Resume with the same `thread_id`.
- On resume, the interrupted node restarts from its first line. Any code before `interrupt()`
  runs again, so it must be idempotent. Put non-idempotent work (payments, emails) after the
  interrupt or in a separate node.
- Never wrap `interrupt()` in a bare `try/except`. It pauses by raising, and a broad except
  swallows the pause.
- Keep the number and order of `interrupt()` calls in a node deterministic, because resume
  values are matched by position. For a "re-ask until valid" flow, use one interrupt per node and
  loop with a conditional edge, not `while True` inside the node.
- `version="v2"` (LangGraph >= 1.1) returns a `GraphOutput` with `.value` and `.interrupts`. The
  default v1 return is a dict with an `"__interrupt__"` key. Dict access on `GraphOutput` is
  deprecated.

### Checkpointers and durability

| Checkpointer | Package / import | Use |
|---|---|---|
| `InMemorySaver` | `langgraph.checkpoint.memory` | Tests, notebooks |
| `SqliteSaver` / `AsyncSqliteSaver` | `langgraph-checkpoint-sqlite` | Single-process local apps |
| `PostgresSaver` / `AsyncPostgresSaver` | `langgraph-checkpoint-postgres` | Production |

```python
from langgraph.checkpoint.postgres import PostgresSaver

with PostgresSaver.from_conn_string(DB_URI) as checkpointer:
    checkpointer.setup()                      # once: creates tables (run in a migration step)
    graph = builder.compile(checkpointer=checkpointer)
```

- `graph.get_state(cfg)` gives the current values and `.next`. `graph.get_state_history(cfg)`
  lists past checkpoints, so you can replay or fork from an earlier `checkpoint_id`.
- `invoke(..., durability="sync" | "async" | "exit")`: use `"sync"` when a crash must never lose
  a completed step, `"async"` (default) for throughput, and `"exit"` to save only at the end.
- Use a `Store` (`InMemoryStore`, Postgres store) for long-term memory shared across threads,
  for example user preferences. Pass it with `compile(store=...)`.
- The default recursion limit has been large since 1.1.4. Still set `recursion_limit` in config
  for agent loops that should stop early.

### Streaming

```python
for chunk in graph.stream(inputs, cfg, stream_mode="updates", version="v2"):
    ...            # per-node state updates; "messages" streams LLM tokens; "custom" for your own events
```

### Prebuilt agent vs custom graph

- `langchain.agents.create_agent(model=..., tools=[...], response_format=...)` (LangChain 1.x)
  is a LangGraph ReAct agent with middleware hooks. Use it when the standard loop plus a
  checkpointer covers your needs.
- Write a custom `StateGraph` when you need explicit approval nodes, deterministic sub-steps or
  parallel branches.
- `ToolNode` and `tools_condition` (from `langgraph.prebuilt`) handle tool execution inside a
  custom graph.

## Testing graphs

```python
def test_small_refund_auto_executes():
    out = graph.invoke({"request": "r", "amount": 5, "log": []},
                       {"configurable": {"thread_id": "t"}}, context=Ctx(max_amount=100))
    assert out["log"] == ["auto", "executed"]
```

- Unit test nodes as plain functions, since they are just functions of state.
- For the whole graph, use `InMemorySaver` and fake the LLM, either through a deterministic stub
  passed via `context` or LangChain's `GenericFakeChatModel`. Assert on the state path, not on
  generated prose.
- Test interrupt and resume explicitly, including the case where the user rejects.

## Pitfalls

- Mutating state in place causes subtle bugs because updates are not applied through reducers.
- Putting LLM clients or DB connections in state means they can't be serialized and the
  checkpoint fails. Pass them through `context`.
- Side effects before `interrupt()` run twice on resume.
- Forgetting the reducer on an accumulating list overwrites it on every node.
- Mixing `Command(goto=...)` with static edges from the same node causes double routing.
- A missing `thread_id` with a checkpointer raises an error. Use a new `thread_id` per
  conversation or job.
- Reaching for multi-agent supervisor setups before a single agent with good tools has failed
  on evals.

Sources:
- https://docs.langchain.com/oss/python/langgraph/graph-api
- https://docs.langchain.com/oss/python/langgraph/interrupts
- https://docs.langchain.com/oss/python/langgraph/persistence
- https://reference.langchain.com/python/langgraph/types/GraphOutput
- https://docs.langchain.com/oss/python/langchain/structured-output
- https://www.anthropic.com/engineering/building-effective-agents
- https://pypi.org/project/langgraph/
