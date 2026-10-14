# Agent loop

An agent loop alternates between model decisions and controlled tool execution until the task is complete.

```text
user request
    ↓
plan / response
    ↓
tool call? ── no ──> final response
    │
   yes
    ↓
validate → authorize → execute
    ↓
tool result or structured error
    └──────────────> next turn
```

## Loop invariants

1. Preserve the complete assistant tool-call turn before appending tool results.
2. Match every result to the originating call identifier.
3. Execute calls in a deterministic order when they have dependencies; parallelize only independent calls.
4. Stop on a final response, cancellation, a hard failure, a user-approval wait, or a configured budget limit.
5. Bound iterations, wall-clock time, tokens, tool output size, and retries.

## Pause and resume

A tool may require user approval or may return a temporary failure. Represent that state explicitly instead of pretending the loop completed. Persist enough state to resume safely, including the conversation, pending call identifiers, retry count, and authorization decision.

Never resume a side-effecting call blindly after a timeout. Re-check idempotency and authorization, then either retry with the same operation key or ask the user.

## Error handling

Separate these cases:

- invalid tool input: return a corrective tool error;
- tool failure: report the failure and let the agent decide whether to recover;
- transport or rate failure: apply bounded backoff;
- policy denial: do not retry without a changed authorization context;
- budget exhaustion: stop and summarize what remains.

The loop is complete only when the final result is checkable against the user's request.
