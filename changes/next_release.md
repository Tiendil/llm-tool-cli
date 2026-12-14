
### Migration

- Parse patterns with `FileGlobPattern.parse(text)`. Replace `glob_capture_names()` with `pattern.capture_names` and `match_glob()` with `pattern.match(path)`.
- Pass pattern text to `enumerate_files()`.

### Changes

- Unified glob parsing, normalization, capture inspection, and matching under `FileGlobPattern`.
