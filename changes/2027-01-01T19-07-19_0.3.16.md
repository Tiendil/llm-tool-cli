
### Migration

- Import `RuntimeConfig` and `runtime_config` from `llm_tool_cli.runtime`.
- In `RuntimeConfig`, replace `cache_dir=root` with `cache=ToolCache(root=root)`. Read the path via `runtime_config.get().cache.root`.
- Drop the project argument from `project_entry()` and `clean_project()`. Both use the active project.
- Get paths directly with `project_entry().unwrap()` or `global_entry().unwrap()`.
- Move `timeout` from `ToolCache` to `project_lock()` or `global_lock()`. Use a `llm_tool_cli.paths.PathSegment` for `name`. Start the `with` block by checking the result.
- Import lock errors from `llm_tool_cli.file_locks.errors`. `Timeout` (`lock_timeout`) replaces `LockTimeout` (`cache_lock_timeout`). `AccessFailed` reports `lock_access_failed`.
- Remove `cache_factory` from `register_cache_clean_command()`. Clean only idle entries.
- In `journal.cmd`, replace `{field}` with `$field`, for example `$message`. Braces are now literal.
  Each argument starting with `$` must name an existing field. A null value produces an empty argument.
- Pass journal data as arguments. Journal commands now receive an empty input stream.
- Resolve the project root once with `resolve_project_root()`. Build absolute project paths and `cwd` from that root.

### Changes

- Each project and the global cache now have independent named locks. Access and cleanup no longer lock the cache.
- `Identifier` subclasses can require a prefix, such as `$` for `VariableName`.
- `llm_tool_cli.subprocesses` validates arguments, substitutes variables and runs commands with optional timeouts.
- Globs follow symlinks even outside the project, return each matching path and skip cycles.
- If the configuration file is a symlink, the link's directory is the project root.
- Cache, state and lock paths support symlinks.
- Cache cleanup skips entries with a symlinked directory or ownership marker. It deletes links in cached data without following them.
