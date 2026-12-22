# Configuration files

## Goal of the document

This document describes shared configuration support.

## Scope

This specification covers reusable configuration fields, file mechanics, and project preparation/scoping.
The following are out of scope:

- application schemas.
- application templates.
- application workspaces.
- CLI presentation.
- exit policy.

## General behavior

Selection/loading MUST be deterministic for the same inputs, cwd, and filesystem.

## Shared root fields

Applications MUST be able to reuse version and session-directory fields independently.
Applications MUST own the supported configuration version and the session-directory default.
The library MUST NOT prescribe versions/defaults.
Shared field failures during file loading MUST use existing schema-validation diagnostics.

### Version

Each schema using shared version validation MUST declare its supported version as a single integer literal.
The shared configuration base MUST validate the required root `version` before other fields.

Version validation MUST inspect original inputs, reject non-integers without coercion (including booleans, floats, and strings), and identify received values in integer-required diagnostics.
The version check MUST reject every integer other than the declared version.
Unsupported version diagnostics MUST identify the received and supported versions.
Other schema failures MUST retain their details.

Version diagnostics MUST provide corrective guidance.
For a missing version, the diagnostic MUST direct users to identify the configuration format.
For an unsupported version, the diagnostic MUST explain when to migrate an older configuration and when to upgrade the tool for a newer one.
Both diagnostics MUST reference the application's `skill migrations` command defined in `specs/behavior/cli.md`.

### Session directory

Session directories MUST use the relative project-path validation and representation defined under Relative project paths in `specs/behavior/paths.md`.
Applications MUST own defaults/storage.

## Path resolution

Paths MUST expand leading `~`/`~user`.
Relative paths MUST use supplied cwd; absolute paths MUST be cwd-independent; relative cwd MUST use process cwd.
Resolution MUST resolve the parent as project root, then apply `specs/behavior/paths.md` containment to the file.
Root/ancestor symlinks MAY resolve; file symlinks MUST be rejected, including internal/broken/looping links.
Neither target nor parent needs to exist.
Application identifier syntax MUST NOT be interpreted.

Resolution MUST NOT discover, read, or create files/directories.
Expected home/parent-resolution failures MUST use configuration-resolution diagnostics; shared containment failures MUST propagate unchanged.

## Existing configuration selection

Explicit paths MUST use shared resolution and override discovery without fallback on missing/unloadable targets.
Otherwise selection MUST search resolved cwd through filesystem-root parents for the supplied filename, choosing the nearest file and skipping directories.
Each candidate MUST pass containment before kind inspection.
Matching symlinks MUST fail without following or falling back.
Selection MUST NOT read/validate contents.

Discovery-only lookup MUST distinguish absence from filesystem failure.
Required selection with no match MUST return a missing-configuration diagnostic, identifying starting directory in `path` and filename/search scope in `reason`.

An explicit path MUST work without a default filename.
Selection MUST report a missing configuration when neither is available.

## Initialization target selection

Initialization MUST resolve an explicit path or the default filename in supplied cwd.
Selection MUST NOT search ancestors, read, or create.

**Example:** Child-directory initialization selects the child's file even when discovery would select a parent's configuration.

## Configuration loading

Reading MUST use the supplied path without discovery/resolution, accept UTF-8 TOML 1.1, and return parsed data without schema application; empty documents MUST yield empty mappings.
Schema loading MUST apply the supplied schema/defaults.
Callers MUST own schema composition/semantics, preserving reused shared validation.
Read failures MUST propagate unchanged; expected schema failures MUST become validation diagnostics; unexpected failures MUST remain exceptions.

Schema validators MAY supply a specialized diagnostic for a single validation failure.
When multiple checks fail, the loader MUST report all failures in one standard validation diagnostic.

## Configuration creation

Creation MUST write exact supplied UTF-8 text to the supplied path without:

- resolution.
- discovery.
- TOML validation.
- schema validation.

It MUST exclusively refuse every existing entry, including symlinks and concurrent creations.
Parents MUST already exist; creation MUST NOT create directories.
Failed writes MAY leave partial new files.

Template creation MUST first read supplied packaged UTF-8 text, leaving targets untouched on read failure even if already existing, then use the same exclusive creation.
Creation failures MUST propagate unchanged.

## Configuration initialization

Initialization MUST select the target then create from template, returning the resolved path only on success.
Callers MUST supply:

- filename.
- cwd.
- resource package.
- template.

They MAY supply an explicit path.

Failed stages MUST propagate unchanged and stop subsequent stages.
File initialization MUST NOT:

- load the created file.
- validate the created file.
- construct workspaces.
- install workspaces.

## Project scopes

On successful entry, a project scope MUST expose the absolute configuration path and its resolved parent directory as the project root.
On exit, it MUST restore the previous binding, including absence.
Preparation failures MUST stop setup and preserve the previous binding and original diagnostics.
Unexpected exceptions MUST propagate.
Project setup MUST leave the runtime protocol, output, application settings and workspace untouched.

### Discovery

Discovery MUST select an [existing configuration](#existing-configuration-selection) without reading or validating it.
A missing file or an explicit path to a directory MUST produce a missing-configuration diagnostic.
Inspection errors MUST produce a discovery failure.

### Loading the active project's configuration

Loading MUST use the active path without repeating discovery or requiring a default filename.
It MUST raise an internal error if no project is bound.
The binding MUST remain unchanged throughout validation and after success or failure.

**Example:** If the file disappears, loading reports a read failure even if a parent has another configuration.

### Initialization

Project initialization MUST [create the starter](#configuration-initialization) without upward discovery and validate it before binding the project.
A missing static default filename MUST raise an internal error before filesystem access.
A failed load or validation MUST leave the created file in place.

### Project configuration validation

Loading and initialization MUST apply the [supplied schema](#configuration-loading), then run the optional application validator once.
Both MUST return the validated configuration or propagate the original failure.

## Failure diagnostics

Expected failures MUST use shared error results with `path`/`reason`; template errors MUST also include `template` and identify target in `path`.
Schema details MUST reside in `reason`.
Available original exceptions MUST remain private causes outside serialized data.

Diagnostics MUST identify the failed operation and distinguish filesystem failures from invalid content.
Content diagnostics MUST distinguish text-decoding failures, invalid TOML, and schema violations.
Creation diagnostics MUST distinguish an existing target from template-read and output-write failures.

Shared containment diagnostics MUST follow `specs/behavior/paths.md`, including rejection of file symlinks.
Existing diagnostics MUST propagate without wrapping/reclassification; unexpected exceptions MUST remain exceptions.
