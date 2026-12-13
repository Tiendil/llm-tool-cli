
### Migration

- Add explicit normalization to consumer fields that relied on `BaseEntity` trimming surrounding whitespace.

### Changes

- `BaseEntity` now preserves surrounding whitespace in strings by default. This change affects all entities that inherit from `BaseEntity` and their fields.
