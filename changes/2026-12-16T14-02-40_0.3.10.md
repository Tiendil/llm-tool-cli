
### Migration

These steps apply to tools that use `BaseConfig` or `ConfigVersion`.

- Declare exactly one version per schema, for example `BaseConfig[Literal[2]]`.
  For a standalone or overridden field, use `version: ConfigVersion[Literal[2]]`.
- Add `migrations` to the document enum passed to `register_skill_command` and package `fixtures/migrations.md`.
  Explain how to identify the file format when `version` is missing and how to migrate older files step by step.
- Verify that `<tool> skill migrations` works even when the configuration fails to load.

### Changes

- Configuration version errors now suggest fixes.
- Pydantic validators can customize diagnostics by raising a subclass of `DiagnosticValueError`.
