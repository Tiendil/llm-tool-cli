
### Migration

- Replace imports and calls to `enumerate_files` with `enumerate_project_files` from `llm_tool_cli.paths`.
- Pass a resolved `ProjectRootPath` and a parsed `ProjectGlobPattern` to `enumerate_project_files(root, pattern)`.
  If starting from a path and text, use the successful results of `resolve_project_root(path)` and `ProjectGlobPattern.parse(text)`.
- Convert absolute or home-relative globs to project-relative or `@/`-anchored patterns before parsing.
- To keep the former default of selecting all files recursively, parse and pass `**/*` explicitly.

### Changes

- `enumerate_project_files()` reuses the supplied root and pattern without resolving the root or parsing the glob again.
- The repository now uses the host-installed Depmesh with configuration v2. The `imports` and `imported_by` lookups were removed. Tach still checks module boundaries.
