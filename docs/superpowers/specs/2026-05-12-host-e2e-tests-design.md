# Host E2E Test Design

## Overview

End-to-end tests for the Host component using inline fake agents (lightweight Starlette apps implementing A2A JSON-RPC) instead of real agent processes. Tests run in-process via uvicorn on random ports with per-test isolation.

## Directory Structure

```
e2e/
  conftest.py          # e2e fixtures (host, fake agents, httpx client)
  test_messaging.py    # proxy/messaging flow (11 tests)
  test_discovery.py    # discovery API (12 tests)
  test_tool_call.py    # agent tool call back (6 tests)
  test_tracing.py      # tracing (8 tests)
  test_registry.py     # registry operations (6 tests)
  test_errors.py       # error handling & edge cases (8 tests)
```

53 total test cases. Full case catalog with execution flows: `docs/superpowers/specs/e2e-test-cases.html`.

## Architecture

### Per-test Isolation

Each test gets an independent Host instance + fake agent(s). All services start in the test process via `uvicorn.Config` on random ports (`127.0.0.1:0`). No shared state between tests.

### Fixtures (function scope)

| Fixture | Creates |
|---------|---------|
| `e2e_host` | In-memory DB → repos → Tracer, Registry, MessageBus → Starlette app on random port. Yields `E2EHostInfo` (base_url, registry, message_bus, task_repo, message_repo, tracer). Teardown: shutdown server, close DB. |
| `fake_agent` | Starlette app implementing A2A JSON-RPC on random port. Configurable behavior via params (echo, sequence, artifact, error, tool_call, etc.). Yields `FakeAgentInfo` (name, url, received_messages). Teardown: shutdown server. |
| `fake_agent_multi` | Starts N fake agents with configurable behavior each. Yields list of `FakeAgentInfo`. |
| `http_client` | `httpx.AsyncClient` pointing at Host. |

### Fake Agent

A single `FakeAgent` class, parameterized by behavior mode:

- **echo**: Returns the received message text in a message event.
- **sequence**: Returns a fixed sequence of SSE events (WORKING → message → COMPLETED).
- **artifact**: Returns artifact_update events instead of message.
- **error**: Returns HTTP 500 or error SSE events.
- **tool_call**: After receiving a message, pauses SSE, makes HTTP requests back to Host API (list_agents / send_to_agent / get_agent_info), then resumes SSE with results.
- **empty_response**: Returns only task_update/status_update events, no message.
- **disconnect_mid_stream**: Sends 1 SSE event then closes connection.
- **record_headers**: Records all request headers for assertion.
- **delayed_start**: Refuses connections for first N attempts, then accepts.

Each fake agent implements `POST /` handling A2A JSON-RPC `SendStreamingMessage` with SSE streaming responses.

### Agent Registration

Host fixture registers fake agents by constructing `AgentConnection(card, url)` with a hand-crafted `AgentCard` (name, description, version, skills) and inserting into `Registry._connections[name]` + `AgentRepo.upsert(status="connected")`. This bypasses `A2ACardResolver` entirely since tests don't need real A2A card discovery.

### Port Allocation

Both Host and fake agents listen on `127.0.0.1:0`. OS assigns random free ports. No port conflicts between parallel tests.

## Test Framework

- **pytest** + **pytest-asyncio** (already in project dependencies)
- All tests use `@pytest.mark.asyncio`
- HTTP calls via `httpx.AsyncClient` (already in test dependencies)
- No additional dependencies needed

## Coverage Summary

| Module | Tests | Focus |
|--------|-------|-------|
| Messaging | 11 | SSE streaming, header handling, MessageBus events, context reuse, create_task |
| Discovery | 12 | All 5 endpoints, filtering, 404, error_message, capabilities with empty agents |
| Tool Call | 6 | list_agents, send_to_agent, get_agent_info via fake agent loop, error paths |
| Tracing | 8 | All event types, ordering, filtering by agent, multi-agent chains, empty trace |
| Registry | 6 | Register, disconnect, reconnect, multi-register, dedup, retry logic |
| Error/Edge | 8 | 404, agent errors, upstream failure, mid-stream disconnect, malformed data, concurrency, self-messaging |

## Relation to Existing Tests

- Existing unit tests (`tests/test_data.py`, `test_core.py`, `test_api.py`) cover internal logic with mocks.
- E2E tests cover real HTTP communication paths. No overlap in coverage.
- E2E tests live in `e2e/` (separate from unit tests in `tests/`).
