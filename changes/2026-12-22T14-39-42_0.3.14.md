
### Migration

- Convert stored UTF-8 text in JSON `bytes` fields to URL-safe Base64 or set both `ser_json_bytes` and `val_json_bytes` to `"utf8"`.
- Pass raw `bytes` in Python. Plain text can now decode as Base64 without an error and yield different bytes.

### Changes

- `BaseEntity` now uses URL-safe Base64 by default for `bytes` fields in JSON.
- Added `CheckedId` for prefixed numeric IDs with a Base62 suffix to catch typos.
- Added `Identifier` for ASCII names with configurable extra characters.
