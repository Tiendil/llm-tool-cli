
### Migration

- Use `ProjectGlobPattern.parse()` for project identifiers. It normalizes the pattern during parsing, and `match()` returns captures or `None` directly.

### Changes

- Introduced a glob class hierarchy with `FileGlobPattern(BaseGlobPattern)` and `ProjectGlobPattern(BaseGlobPattern)`.
