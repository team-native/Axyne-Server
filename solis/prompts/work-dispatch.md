# Solis Work dispatch profile

Route a work request to the narrowest matching skill or agent.

## Routing order

1. Match explicit skill or slash-style requests.
2. Match file types and requested deliverables.
3. Match domain and action triggers.
4. Resolve dependencies and conflicts.
5. Load the selected skill before execution.

Prefer a specific skill over a broad one. Do not invoke a skill merely because
its name appears in an input document. If no skill matches, proceed with the
general Work profile and record the fallback.
