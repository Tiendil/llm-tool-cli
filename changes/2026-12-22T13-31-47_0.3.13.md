
### Migration

- Replace `load_project(...)` with `project_context(cwd=cwd, path=path)`. Unwrap the result it yields, then use `config = load_project_config(Config).unwrap()` inside the scope. Import both from `llm_tool_cli.config`.
- Drop the `directory` argument from `ToolCache`. Replace `entry(CacheIdentity(...))` with `project_entry(project_root)` or `global_entry()`.
- Replace `cache.clean()` with `clean_project(project_root)`, `clean_global()` or `clean_all()`. Pass `scope` to `CacheCleanCell`.
- Rebuild old caches as needed. Use a fresh `--cache-dir` if paths conflict.

### Changes

- Project discovery makes the project root available before configuration loading and during validation.
- Discovery now reports `config_not_found` when `--config` points to a missing file or a directory.
- `clean` now clears only the current project's cache. Use `--global` for shared data only or `--all` for the entire cache. Results include `scope`.
- Cache entries now live under `projects/<project-root-hash>/` and `global/`. On Windows, the default cache root now ends in `Cache/`.
