
### Changes

- Added reusable Pydantic validation to `ProjectPathId`, `RelativeProjectPath`, and `ConfigFilename` without changing direct typed construction. The annotations follow the normal model whitespace handling and reject noncanonical identifiers, absolute paths and parent-directory references in relative project paths, and invalid default filenames.
