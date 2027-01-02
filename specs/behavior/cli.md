# Shared command-line setup and options

## Goal of the document

This document describes shared command-line application support.

## Scope

Reusable application setup and shared command behavior at the caller and CLI boundaries; consumer operation policy, configuration schemas/loading mechanics, and general cell formatting are out of scope.

## Application setup

Applications MUST be independently configurable command groups using consumer help, even with one command.
Root options MUST retain parsed inputs without loading configuration or choosing command defaults.
Applications MUST be able to register custom commands before execution.
Root/subcommand `-h`/`--help` MUST show framework text describing commands/arguments/options and exit successfully without configuration.

Root `--show-completion` MUST print a shell script; `--install-completion` MUST install only when explicitly invoked.
Construction/ordinary execution MUST NOT install completion.
Completion MUST include registered commands, options, and document choices.

## Application identity

Immutable static identity MUST be initialized before parsing/shared rendering using one canonical tool name.
The canonical name MUST supply both per-tool storage names and rendering identity.
Cell labels MUST derive from that name under `specs/behavior/protocol.md` rather than be configured independently.
It MUST remain separate from invocation/workspace settings.
Unset access MUST raise an internal exception.
Automatic discovery and project initialization MUST require a static default filename.
Parsing, rendering and use of an explicit `--config` path for discovery and loading MUST work without one.
When supplied, the default filename MUST be a string representing one nonempty filesystem component other than `.` or `..`.
Static settings MUST preserve the supplied filename text.
Identical initialization MUST succeed unchanged; conflicting names or filenames MUST raise internal errors without replacing settings.

**Example:** Initializing the name `demo` supplies `demo` for storage and the derived `DEMO` label for invalid-protocol output before the root callback runs.

## Global options

Options MUST distinguish explicit/unspecified protocol and retain optional unresolved configuration input.
Absent paths MUST remain absent for later selection.

Callers MUST be able to build a follow-up command prefix from the active settings.
The prefix MUST start with the canonical tool name, `-p` and the effective protocol.
It MUST include `--config` and the absolute configuration path if and only if a project is active.
It MUST end with `--cache-dir` and the resolved cache root if and only if the caller supplied `--cache-dir`.
Each argument MUST be a separate string without shell quoting.

## Configuration option

Global `--config PATH` MUST precede the subcommand and parse filesystem paths without:

- home expansion.
- resolution.
- existence checks.
- kind checks.
- readability checks.

Configuration-dependent operations MUST validate paths and report their diagnostics when used.
Unusable paths MUST NOT prevent configuration-independent commands.
Missing option values MUST remain parsing errors.

**Example:** If `--config` points to a directory, project discovery reports a missing configuration.
The same option leaves `version` unaffected.

## Cache directory option

Global `--cache-dir DIRECTORY` MUST precede the subcommand and retain an optional filesystem path without resolving it or accessing cache storage during parsing.
Missing option values MUST remain parsing errors.
Command setup MUST select the effective root under Cache roots in `specs/behavior/paths.md` using the supplied override, canonical tool name, and invocation working directory.
Selecting the root MUST NOT create cache storage or acquire cache locks.

## Protocol option

Global `-p PROTOCOL`/`--protocol PROTOCOL` MUST be aliases preceding the subcommand.
Values MUST match shared protocol names exactly/case-sensitively; omission MUST remain unspecified.
Help MUST use `PROTOCOL` and describe accepted values/defaults.

Invalid values MUST stop before execution, emit one LLM error cell on stdout, and exit `1`.
The cell MUST use initialized identity and the shared invalid-argument diagnostic, with a reason naming rejected/accepted values.
This fallback MUST always be LLM and require no runtime/project settings.
Missing option values MUST remain framework parsing errors.

## Invalid-argument diagnostics

Explicit validation, including consumer checks, MUST report an invalid-argument diagnostic with textual `reason` as its formatted message under the Environment-error cells contract in `specs/behavior/protocol.md`.
Construction MUST NOT:

- select protocol.
- select stream.
- output.
- terminate.

The CLI boundary MUST use the declared error exit status.
Unadapted framework parsing MUST retain its diagnostics.

## Invocation context

Command setup MUST make the selected protocol and cache available through output delivery.
Callers MUST also be able to tell whether the user supplied `--cache-dir`, even when the path matches the default.
The cache override MUST expose the resolved cache root when the user supplied `--cache-dir` and be absent otherwise.
These settings MUST be available without a framework context or an active project.
The [cache root](#cache-directory-option) MUST resolve to an absolute path.
If resolution fails, setup MUST stop before execution and preserve the caller's runtime and output state.
Setup MUST report the original diagnostics in the selected protocol.

Commands using an existing project MUST complete [discovery](./config.md#discovery) from the invocation working directory and optional `--config` path before project-dependent work.
They MAY skip configuration loading.
Discovery failure MUST stop that work and preserve the original diagnostics in the selected protocol.
The [active project](./config.md#project-scopes) MUST remain available through output delivery.
Projectless commands MUST skip discovery even with `--config`.

Each command MUST start with fresh output state without changing unrelated caller context.
Command closure MUST restore the caller's preceding runtime settings, project, and output state, including absence, after success, failure, or early exit.
Application and command registration MUST NOT resolve paths, load workspaces, or emit.
Output MUST default to stdout and honor the command's effective protocol throughout execution.

Successful completion MUST deliver results then warnings before command closure.
Every shared command MUST follow the same completion and failure behavior as custom commands.
Error reporting MUST NOT require consumer runtime resources to remain active.

## Protocol selection

Explicit protocol MUST win; otherwise command named `skill` MUST use LLM, all others human.
The effective protocol MUST be available to the caller before execution.

**Example:** Skill defaults to LLM, version to human; explicit human overrides skill's default.

## Skill command

`skill [DOCUMENT]` MUST use consumer choices/resources, including `usage` as the omitted-argument default.
Applications using shared configuration version validation MUST provide `skill migrations` with instructions for identifying and migrating older configuration formats.
Document retrieval MUST follow `specs/behavior/skills.md`.
Validation/help/completion MUST share exact case-sensitive choices.
Unknown names MUST fail through the framework with exit `2` before loading.
The command MUST NOT require workspace configuration or application-specific runtime preparation.

Protocol selection MUST follow the Protocol selection contract above.
Success MUST emit one stdout Markdown cell with kind/type `skill` and selected `document`, carrying consumer content under the Cell formatting contract in `specs/behavior/protocol.md`, then exit `0`.
Read failures MUST use shared skill-read diagnostics and exit `3`; unexpected exceptions MUST propagate.

## Version command

Version MUST look up the supplied distribution's installed metadata during execution, never cache it at registration.
Registration/help MUST NOT require metadata.
No positional arguments or command-specific options MUST be accepted.
It MUST NOT require workspace configuration or application-specific runtime preparation.
Protocol selection MUST follow the Protocol selection contract above; success MUST emit one metadata-only version cell to stdout and exit `0` under `specs/behavior/protocol.md`.
Help MUST describe installed-version printing without consumer-specific wording.
Lookup failures, including missing metadata, MUST propagate without error cells or successful fallback.

## Initialization command

Init MUST use:

- the consumer schema.
- the consumer template.
- optional consumer help.
- the static filename.

Registration/help MUST NOT prepare projects or require existing configuration.
No positional arguments or command-specific options MUST be accepted.
Initialization MUST use invocation cwd and optional unresolved input, create/validate before exposing the project or reporting success, and retain the project through output.
Failed validation MUST leave the created file without replacing the caller's active project.
Success MUST emit one creation cell with the active path under the selected protocol and `specs/behavior/protocol.md`.
Expected failures MUST follow Command error handling below without success output; unexpected exceptions MUST propagate.
Application-specific runtime preparation MUST NOT be required.

## Cache cleanup command

Registration MUST expose one `clean` command directly on the supplied application without adding a command group.
Callers MUST be able to supply command help.
Help MUST describe the default and both flags.
The command MUST accept no positional arguments and require no confirmation.
It MUST [clean the invocation's cache](./cache.md#cleanup) without reading configuration contents.

- `clean` MUST discover the current project and clear only that project's entry.
- `clean --global` MUST clear only the global entry.
- `clean --all` MUST clear the global entry and all project entries.

Both flags MUST skip discovery even with `--config`.
Combining them MUST produce an invalid-argument diagnostic before discovery.
Registration, help and completion MUST NOT prepare or access the cache.
Invalid arguments or failed discovery MUST stop execution before cache preparation or access.
The command MUST retain caller resources through delivery and release them at closure, including on failure.
Expected cache-selection or cleanup failures MUST follow Command error handling below without success output; unexpected exceptions MUST propagate.

Success MUST emit one metadata-only cell with kind `cache`, including for an absent or already empty cache.
Its metadata MUST contain:

- `type` — `cache`.
- `operation` — `clean`.
- `scope` — `project`, `global`, or `all` for the selected cleanup scope.
- `cache_dir` — the effective absolute cache-root path.
- `outcome` — `cleaned` when owned entries were removed, or `unchanged` otherwise.

Every protocol MUST carry the same payload under Cell formatting in `specs/behavior/protocol.md`; automation `content` MUST be null.

## Command error handling

Command error reporting MUST use an already selected protocol and accept only valid failed-result payloads.
Malformed payload failures MUST propagate unchanged before any partial diagnostics; unrelated/framework control-flow exceptions MUST also propagate.

Reported errors MUST render in original order under the Environment-error cells contract in `specs/behavior/protocol.md` and terminate with aggregated status.
Command error reporting MUST NOT forward diagnostics to journals or create journal records.
Reporting MUST preserve the original error list without mutation.
Errors MUST use the emitter stream, default stdout in every protocol regardless of package ownership.

Success MUST flush without forced termination.
Expected failure MUST suppress pending ordinary results, report errors, then deliver warnings.
Unexpected exceptions/framework exits MUST NOT flush pending ordinary results.

Explicit error-list reporting MUST offer the same stream/exit behavior, including before command execution.
Early reporting MUST NOT require cache-location selection or cache access.
Reporting MUST retain any existing effective cache location and restore the caller's runtime settings, including absence, after delivery or a delivery failure.
Early validation MUST use a supplied fallback protocol without consuming another command's pending output.
Command failure MUST preserve that command's pending warnings.
Empty error lists MUST emit nothing and terminate according to the Exit statuses contract below.

Every shared command MUST follow this error-handling contract.

## Exit statuses

Success MUST use `0`; expected failures MUST use each diagnostic's declared exit status, with these defaults unless overridden:

- Explicit shared invalid arguments — status `1`.
- Configuration errors — status `2`.
- Other environment errors, including unreadable skills — status `3`.

Exit-status aggregation MUST choose the highest declared status independently of order, preserving diagnostic order.
Empty/all-zero lists MUST yield `0`.
Framework parsing MUST retain `2`, not become `1` merely for uniformity.
Consumers MAY declare diagnostic exit-status overrides; command termination MUST occur only at the CLI boundary.
