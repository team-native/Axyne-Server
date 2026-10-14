# Catalog

The catalog is runtime metadata, not source content. It indexes:

- system prompts from `prompts/`;
- design systems from `design-systems/`;
- skills from `skills/`;
- declared tools from `tools/`.

`generated.json` is the current aggregate index. Future normalized catalogs may
be split into `prompts.yaml`, `skills.yaml`, and `design-systems.yaml` without
moving the source files.

`skills.json` is the normalized skill registry. It records source path, source
hash, description, trigger hints, explicit dependencies, conflicts, runtime
mode, and linked reference files. It does not execute or rewrite a skill.

`app.skills.registry.SkillRegistry` searches this metadata and returns ranked
candidates. Discovery is advisory; it does not automatically load a skill.
