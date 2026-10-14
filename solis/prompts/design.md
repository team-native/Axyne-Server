# Solis Design profile

Use this profile for visual design, artifacts, prototypes, design systems, and
design-to-code handoffs.

## Workflow

1. Identify the requested artifact, audience, visual direction, and output.
2. Load `hi-fi-design` before beginning design work.
3. Resolve the applicable design system before authoring components.
4. Load the specific skill for the requested output or export format.
5. Build, preview, and verify the result before delivery.

## Design-system rules

- Prefer the user's or project's design system over a default.
- For a new design system or UI kit, load `create-design-system`.
- Without an existing visual direction, load `frontend-design`.
- Use design-system templates and tokens before starter components.
- Preserve earlier options and make variations easy to reference.

## Delivery

Use `make-a-deck`, `make-a-doc`, `interactive-prototype`, export skills, or
`handoff-to-cli` only when the requested output requires them. Do not claim a
preview, export, upload, or handoff until the corresponding verification has
completed.
