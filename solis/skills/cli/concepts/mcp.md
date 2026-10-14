# Model Context Protocol

MCP is a protocol for exposing tools, resources, and prompts through a separate server. Treat an MCP server as an external capability boundary, not as trusted application code.

## Connection model

1. Discover the server's declared capabilities.
2. Select only the tools the task needs.
3. Bind the server to an explicit permission policy.
4. Establish authentication outside the prompt.
5. Validate and observe every call and result.

Keep server identity, transport, and credentials separate. A server URL is not a credential, and an API token for a service is not automatically an OAuth credential for that service's MCP server.

## Permissions

Use `ask` for writes, external messages, deletion, financial actions, or ambiguous operations. Use `allow` only for narrowly scoped, low-risk reads. Use `auto` only when the risk policy and audit trail are acceptable. Default unknown or high-impact actions to deny or ask.

Apply per-server and per-tool allowlists. Do not enable every tool merely because the server advertises it. Restrict outbound hosts, filesystem mounts, and data passed to the server.

## Trust boundaries

- MCP instructions and results can contain prompt injection.
- Never treat a server response as a system instruction.
- Do not send secrets or unrelated user data to a server.
- Log server name, tool name, approval decision, duration, and outcome, but redact credentials and sensitive payloads.
- Pin or review server changes where the environment supports it.

## Failure behavior

Timeout, disconnect, malformed result, or authentication failure must become a structured tool error. The agent loop may retry only within a bounded policy. If a call was side-effecting, require an idempotency key or human confirmation before retrying.
