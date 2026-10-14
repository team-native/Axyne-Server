---
name: concepts
description: |-
  Provider-neutral concepts for tool use, agent loops, and Model Context Protocol integrations.
  TRIGGER — read when designing or reviewing an agent that calls tools, loops over tool results, or connects to MCP servers.
user-invocable: true
---

# Agent concepts

Use these references when the task is about agent behavior rather than a specific API, SDK, endpoint, or provider platform.

- Tool definitions and safe execution → `tool-use.md`
- Agent loop state and continuation → `agent-loop.md`
- MCP server discovery, permissions, and credentials → `mcp.md`

Keep provider-specific transport, authentication, headers, URLs, package names, and model catalogs outside this skill. The runtime adapter supplies those details.
