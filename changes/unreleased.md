
### Migration

- If you stored `bytes` fields as UTF-8 text in JSON, convert those values to URL-safe Base64 before loading them with the new defaults.
  To keep the previous format, set `ser_json_bytes="utf8"` and `val_json_bytes="utf8"` in the model's `ConfigDict`.
- In Python, pass raw `bytes` to byte fields. When a field accepts strings, validation now decodes them as Base64, so plain text such as `"test"` can silently produce different bytes.

### Changes

- `BaseEntity` now reads and writes `bytes` fields as URL-safe Base64 in JSON by default, so arbitrary binary data can round-trip.
- Subclass `llm_tool_cli.core.entities.CheckedId` and set `prefix` to create numeric IDs with a Base62 suffix that helps catch typos. With `prefix = "job"`, `JobId.build(42)` produces `job-42-Q`. Use `JobId.is_valid(text)` to check an ID or `JobId(text).number` to read its number.
