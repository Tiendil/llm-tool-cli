
### Changes

- Added `command_prefix()` to build follow-up commands with the current tool name, protocol, project configuration and any explicit cache override.
- Added `RuntimeConfig.cache_dir_override` to return the resolved cache path when the caller supplied `--cache-dir`.
