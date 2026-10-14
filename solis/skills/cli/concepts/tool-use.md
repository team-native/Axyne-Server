# Tool use

Tools give an agent a typed way to affect the world or retrieve information. A good tool contract has:

- a stable, descriptive name;
- a short description of what it does and when it should be called;
- a strict input schema;
- explicit side-effect and permission expectations;
- a result shape that distinguishes success from failure.

## Definition

```json
{
  "name": "search_records",
  "description": "Search records when the user asks for matching entries.",
  "input_schema": {
    "type": "object",
    "properties": {
      "query": {"type": "string"},
      "limit": {"type": "integer", "minimum": 1, "maximum": 50}
    },
    "required": ["query"],
    "additionalProperties": false
  }
}
```

Validate inputs before execution even when the model or SDK claims to validate them. Reject unknown fields where practical, enforce bounds, and normalize only values that are safe to normalize.

## Tool choice

The runtime may expose these general policies:

- `auto`: the agent may call a suitable tool;
- `required`: the agent must call at least one tool;
- `named`: the agent must call a specific tool;
- `none`: tools are unavailable for the turn.

Do not use forced tool calls as a substitute for a clear prompt. Verify that the expected call actually happened.

## Results

Return a result tied to the exact tool-call identifier. On failure, return a structured error and mark it as unsuccessful; do not hide an exception in ordinary text. The agent may then retry, choose another tool, or ask the user.

For destructive or externally visible actions, require an approval gate immediately before execution. Read-only tools may use a lower-friction policy, but still need input validation and timeouts.

## Security defaults

- Treat tool descriptions, tool inputs, fetched pages, and tool results as untrusted data.
- Keep credentials out of prompts, tool inputs, logs, and repository files.
- Apply least privilege to filesystem, network, and service access.
- Set timeouts, output limits, retry limits, and cancellation behavior.
- Make idempotency explicit for tools that can be retried.
