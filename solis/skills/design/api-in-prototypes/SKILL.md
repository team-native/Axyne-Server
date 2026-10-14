---
name: api-in-prototypes
description: "Call Solis from your HTML artifacts via window.solis.complete"
user-invocable: true
---

# Solis API in prototypes

Your HTML artifacts can call Solis via a built-in helper. No SDK or API key needed.

```html
<script>
(async () => {
  const text = await window.solis.complete("Summarize this: ...");
  // or with a messages array:
  const text2 = await window.solis.complete({
    messages: [{ role: 'user', content: '...' }],
  });
})();
</script>
```

Calls default to the configured `SOLIS_MODEL_ID` with a 1024-token output cap. The body may also set `model` through the configured adapter, `max_tokens` (up to 32000), `system`, `tool_choice`, and client `tools` — standard Messages API shapes, except each tool also carries `run: async (input) => string` and the helper executes tool calls in-page and loops (max 8 model calls), resolving with the final text. Handler throws become is_error tool_results. Server tools (web search etc.) are rejected; no streaming; rate-limited 15 calls/minute per user, loop iterations included. Shared artifacts run under the viewer's quota.
