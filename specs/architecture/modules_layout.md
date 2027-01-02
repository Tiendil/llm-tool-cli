# Package architecture

## Goal of the document

This document describes package ownership, public interfaces, and consumer boundaries.

## Scope

Python package organization and dependency direction; individual capability behavior and development-tool implementation are out of scope.

## Package layout

The distribution MUST be `llm-tool-cli`, with root package `llm_tool_cli`.
New modules MUST own coherent responsibilities required by implemented capabilities.
Structure SHOULD grow with behavior rather than preallocate hypothetical features.

## Consumer boundaries

The library owns reusable CLI support; consumers own product behavior and capability composition.
Production code MUST NOT import or depend on applications that consume the library.
Dependencies used only for repository development MUST NOT become runtime dependencies.

**Example:** Shared configuration loading can validate an application-supplied schema without importing the application.

Shared contracts MUST distinguish library and consumer responsibilities.
Consumer defaults and policies SHOULD remain consumer-owned unless intentionally shared; consumer domain entities MUST remain consumer-owned.

Callers of shared CLI support MUST supply result logic cells or ordered subclass collections and MAY submit them directly to shared output.
The CLI MUST configure delivery without assembling payloads from internal results.
Application-specific projections MUST remain consumer-owned; shared protocol owns interfaces and rendering infrastructure.
Constructing typed logic cells MUST NOT count as protocol-specific rendering or require consumer CLI dependencies.

## Module responsibilities

Module names SHOULD identify responsibilities for discoverability, not implementation techniques unless those are stable responsibilities.
Entities/errors MUST belong to their concept's owner; shared infrastructure MUST remain independent of specialized capabilities.

Optional conventional submodules MAY be:

- `entities` — Typed values and structures.
- `errors` — Environment errors and internal exceptions.
- `utils` — Technical helpers without a narrower owner.
- `tests` — Colocated behavior tests.
- `tests.make` — Reusable test-object constructors.
- `tests.helpers` — Reusable test setup and verification.

These MUST NOT be added merely for symmetry.
Modules defining expected fatal errors MUST provide `errors`; other architecture requirements may also require a listed submodule.

### Core and context

Core MUST own:

- result propagation.
- shared entities.
- error bases.
- common application identity.

Capability errors and consumer presentation metadata MUST retain their respective owners.
Application identity MUST remain independent of path semantics and application resource setup.

Public `core.context` MUST provide independent, named, typed resource bindings.
Bindings MUST support:

- access.
- presence checks.
- initialization without reassignment.
- synchronous temporary scopes that restore the previous binding.

Unset access and repeated initialization MUST raise internal errors identifying the affected binding.
Bindings MUST be framework/service-independent.
Applications MUST own binding instances, objects, and setup; bindings MUST NOT prohibit explicit arguments.

### Settings and project preparation

Settings MUST be independent, framework-free frozen values accessed through typed context bindings.
Ownership MUST separate these lifetimes:

- `core.settings` — Static application identity and optional default configuration filename.
- `runtime` — Output protocol and cache for one command, with or without a project.
- `config.project` — Selected absolute configuration path and project root derived from its parent.

The `runtime` package MUST expose `RuntimeConfig` and its `runtime_config` binding.
`RuntimeConfig` MUST hold the invocation's `ToolCache`.

Applications using automatic discovery or initialization MUST declare their default filename in static settings without competing constants.
Static settings MUST supply one canonical tool name shared by rendering and per-tool storage selection.
Identity initialization MUST follow Application identity in `specs/behavior/cli.md`.
Static settings MUST NOT store a separately configurable cell label.

`config.project` MUST separate three responsibilities.

- Discovery MUST bind an existing project's location without reading the file.
- Loading MUST use the active project's path and leave its binding unchanged.
- Initialization MUST validate the starter before binding the new project.

Discovery and initialization MUST provide synchronous scopes.
Loading and initialization MUST share [configuration validation](../behavior/config.md#project-configuration-validation).

Callers MUST retain project contexts through dependent execution/output; CLI callers MUST register them in framework resource lifecycles.
Projectless commands MUST NOT establish project bindings.
Domain operations that need the current project's location MUST use the active binding.
Settings MUST be the sole source of their fields, without copies in application state.
Application settings and derived runtime objects MUST remain consumer-owned and separate.

Shared test fixtures MUST support isolated settings scopes with restoration.
Runtime, project, and static settings MUST be independently preparable; tests requiring only a project root MUST NOT need configuration loading.

### CLI

The library MUST own Typer's runtime dependency/version constraint, global-option parsing, and command-specific defaults.
Shared command context MUST read parsed root parameters and bind effective runtime settings and fresh output through framework resources.
It MUST retain unresolved optional configuration input separately and read effective protocol from active settings without copying.
CLI callers MUST register discovery separately from command setup for operations that use an existing project.
Protocol selection MUST follow `specs/behavior/cli.md`.

Commands MUST submit cells directly to shared output.
Shared command scope MUST compose context setup, error handling, and output finalization.
Consumer command scopes MUST compose it while retaining ownership of application resources, journal construction, and their setup/cleanup.
Shared error reporting MUST use self-contained errors, without journal delivery, consumer factories, or extended runtime scopes.
Framework-managed output/project bindings MUST survive finalization.

Shared application construction MUST provide:

- an ordinary command group.
- root options.
- help aliases.
- completion availability.

The root callback MUST retain unspecified inputs without a separate global-options binding.
Consumers MUST register their own commands and parse remaining options.

Shared command registration MUST support these capabilities independently of consumer command contexts:

- packaged skill documentation, using consumer document choices and resources.
- installed-version reporting, using consumer distribution identity.
- project initialization, using the consumer schema and template.
- cache cleanup.

Shared commands MUST use shared command scope for protocol selection, output, and finalization.
Initialization MUST use shared project preparation with invocation cwd/unresolved input and emit a creation acknowledgement with the active path.
Registration MUST NOT prepare projects; schema and starter contents MUST remain consumer-owned.
The [cleanup command](../behavior/cli.md#cache-cleanup-command) MUST delegate storage and output projection to `tool_cache`.
Command setup MUST use `tool_cache` to select the [cache root](../behavior/paths.md#cache-roots).
Consumers MUST choose the command group and cache policy.

CLI MUST use core exit-status policy and the categories in `specs/behavior/cli.md`, without replacing consumer failure categories.
Shared option parsing MUST defer configuration-path validation and preserve explicit versus unspecified protocol.
Shared parsing and consumer explicit argument validation MUST use the same typed invalid-argument diagnostic directly, carrying the rejection reason without wrappers or duplicates.

### Paths

`paths` MUST own shared lexical path values and project-path interpretation under `specs/behavior/paths.md`.
Core MUST remain independent of path operations.
Lexical normalization MUST remain filesystem-independent.
Consumers MUST own domain-specific path semantics and policies for handling shared path results.

Public path interfaces MUST distinguish the following through semantic types:

- untrusted filesystem inputs.
- canonical identifiers.
- standalone path segments.
- resolved roots.
- paths checked for [containment](../behavior/paths.md#filesystem-containment).
- configuration paths.
- relative project paths.
- glob patterns.

These distinctions MUST communicate interpretation and established guarantees without repeating validation at every call.
Merely constructing any of these values MUST NOT establish resolution, existence, or containment:

- input paths.
- configuration paths.
- relative paths.
- glob patterns.

The public path boundary MUST provide:

- canonical checks.
- component extraction.
- normalization.
- filesystem conversion.

Operations MUST distinguish fallible resolution/validation from direct operations whose typed preconditions establish valid input.
`paths` MUST own hashing of resolved absolute paths.
`paths.globs` MUST own filesystem-independent glob operations.
`paths.enumeration` MUST own file discovery and use `paths.globs` for pattern matching.
`paths.errors` MUST own typed failures for:

- invalid paths.
- invalid patterns.
- filesystem resolution.
- filesystem enumeration.

Failures MUST preserve relevant input, reason, and private causes.

### Subprocesses

`subprocesses` MUST own command validation, substitution, execution, byte streams and timeouts.
`CommandArguments` MUST require a nonempty executable followed by optional arguments, all strings without NUL.
`CommandTemplate` MUST also validate arguments starting with `$` as whole `$name` references.
`resolve_arguments()` MUST substitute each reference once from the supplied mapping or report the first invalid argument by index.
`run_command()` MUST pass arguments literally.
Callers MUST choose whether to substitute variables and MUST interpret the exit status.

### Process coordination

`file_locks` MUST own reusable exclusive process-lock scopes and acquisition diagnostics.
Callers MUST own coordination locations, acquisition policy, and operation lifetimes.
Locking MUST remain independent of cache payloads, project configuration, and application-specific persisted records.

### Cache storage

`tool_cache` MUST own:

- disposable storage for project and global entries.
- entry identity and ownership tracking.
- named locks per entry.
- ownership-aware cleanup for one project, the global entry, or the entire cache.

Cache identity MUST remain independent of payload semantics and persistence representation.
`tool_cache` MUST follow the [cache contract](../behavior/cache.md).
Named locks MUST use `file_locks` and preserve its diagnostics.
Project operations MUST get the active root from `config.project`.
Cache storage MUST remain independent of tool identity discovery and runtime settings.
Consumers MUST decide what to cache and how to coordinate access.
Public `tool_cache.cells` MUST own pure cache-result projections independently of storage effects and output delivery.

### SQLite

The `sqlite` extra MUST provide `sqlite-utils` for queries and migrations.
Other features MUST work without this extra.

The `sqlite` package MUST manage [project databases](../behavior/sqlite.md), including connections, migrations and transactions.
It MUST use the runtime cache for disposable databases and `file_locks` to coordinate persistent databases.
It MUST disable `sqlite-utils` plugins so installed extensions cannot change connection setup.
It MUST translate SQLite database errors and Pydantic errors in stored data into shared diagnostics.

Consumers MUST supply migrations, queries and row decoding.
They MUST group changes that commit together in one write callback and keep in-memory state consistent after rollback.
They MUST validate other inputs outside database callbacks.

### Tool state directories

`tool_state` MUST own per-user tool-state directories shared across projects.
The directory abstraction MUST own location selection, contained path resolution, and named locks through `file_locks`.
It MUST NOT own:

- cache locations.
- project identities.
- configuration loading.
- application operation policies.

Cache and state location selection MUST use the shared application identity independently of project configuration and application resource bindings.
Location selection and child-path resolution MUST follow Tool storage locations in `specs/behavior/paths.md` through shared path facilities.
Public `tool_state.project_locks` MUST coordinate project operations using shared path hashing, state directories and file locks.
Project coordination MUST propagate lower-level diagnostics unchanged.
Callers MUST own project selection, acquisition policy, and operation lifetimes; project coordination MUST NOT load or activate projects.

### Configuration files

`config` MUST own reusable selection/loading/creation under `specs/behavior/config.md` and publicly expose file operations.
`config.fields` MUST provide independently reusable version and session-directory fields without a common application base.
Session-directory fields MUST reuse validation provided by the shared relative project-path type.

Applications MUST own:

- schemas.
- the single configuration version supported by each schema.
- selected fields.
- defaults.

The library MUST NOT prescribe schema versions/defaults; fields MUST NOT access contexts or filesystems.
Configuration operations MUST preserve the semantic distinction between configuration paths and other filesystem inputs.
Creation MUST accept unvalidated target paths; selection and resolution MUST establish the guarantees required by their contracts.

Consumers MUST supply the working directory and any required default filename.
They MUST own templates, schemas and application resource setup.
Shared project contexts MUST manage project settings/scopes.
Configuration errors MUST belong to `config.errors`.
Template-read diagnostics MUST retain:

- target.
- template.
- reason.
- private original cause.

### Protocol and skills

`protocol` MUST own:

- protocols.
- cell construction/formatting.
- error cells.
- JSON Lines serialization.

Protocol identifiers and JSON Lines serialization MUST depend only on the standard library.

Ownership MUST separate presentation data from formatting:

- `protocol.logic_cells` — Typed projection data and protocol-specific projection.
- `protocol.output_cells` — Prepared output data and complete format-specific rendering.
- `protocol.journal` — Shared journal records independent of delivery.
- `protocol.errors` — Internal failures of projection and formatting contracts.

Output/logic cells and rendering contexts MUST inherit the shared base entity.
Uniform projection MUST support identical payloads across protocols and be reused by shared content/error cells.
Multiple-output or differing-payload cells MUST retain their own logic-cell projections.
Logic cells MUST hold projection data.
They MUST NOT hold or perform:

- output ids.
- cached output cells.
- filesystem access.
- output writing.

Projections MUST select/construct concrete output types, without a separate application-facing selector.
Projections/formatting MUST have no output side effects; the emitter MUST own batch rendering and writing.
Generic human formatting MUST remain extensible through specialized output-cell implementations; diagnostic logic cells MUST select their human presentation independently of LLM and automation presentation.
The following MUST remain consumer-owned:

- kinds.
- content.
- domain context.
- projections.

Shared delivery/error handling MUST remain consumer-independent.

`skills` MUST own protocol-independent packaged text loading and typed read failures.
Loading MUST use Python's standard package-resource support to locate installed resources independently of cwd and filesystem package layout.
Consumers MUST own document choices, package selection, and Markdown resources.

## Import boundaries

Public boundaries MUST distinguish supported interfaces from internals and MAY be package roots or declared public submodules.
Implementations MUST live in dedicated submodules.
Initializers MUST contain only documentation, metadata, and imports/re-exports; they MAY be empty.
Re-exports SHOULD improve the supported interface while keeping ownership clear.

Cross-module production imports MUST use declared boundaries; same-owner submodules MAY import directly.
Production MUST NOT import tests, helpers, or development scripts.
Configured boundaries MUST reflect actual ownership/direction and MUST be updated when new modules change them.
`subprocesses` MAY depend only on `core`.
`file_locks` MAY depend on `core` and `paths`; `tool_state` MAY also depend on `file_locks`.
`runtime` MAY depend on `core`, `paths`, `protocol` and `tool_cache`.
`sqlite` MAY depend on `core`, `config.project`, `paths`, `file_locks` and `runtime`.
`tool_cache` MAY depend on:

- `core`.
- `config.project` for the active project root.
- `paths`.
- `file_locks`.
- generic `protocol` interfaces for cache-result cells.

Cache and state storage MUST NOT depend on each other for identity.
Cache-specific cells MUST remain within the `tool_cache` module boundary; `protocol` MUST NOT depend on cache-specific values or cells.
These storage foundations MUST NOT depend on configuration loading, CLI setup, or output delivery.
Configured dependency checks MUST enforce the specified ownership and dependency direction.
Check configuration MUST NOT permit undeclared dependencies merely to silence a finding.

Shared test-only protocol helpers MUST support generated-id validation, comparison of payloads independently of those ids, and assertions against typed environment errors.
Error assertions MUST reuse payload normalization; callers MUST own output parsing/filtering.

## Output delivery

`output` MUST expose an emitter interface and independent typed context binding.
Emitters MUST support:

- logic-cell submission.
- explicit message journaling.
- flushing.
- discarding pending ordinary results while retaining warnings.

Cell submission MUST return a shared result so callers can handle failed merges.
Explicit message journaling MUST return `None`.

Emitters MUST accept a consumer factory for explicit message journaling, defaulting to the shared journal cell.
The factory MUST receive `content` and `actor_id` as keyword arguments and return a shared journal-cell subtype.
Directly submitted cells MUST bypass that factory.
Omitted actors MUST derive from runtime protocol; explicit values, including absence, MUST remain unchanged.

The shared stream emitter MUST accept an optional text stream at construction.
Every cell MUST use that stream, defaulting to current stdout at delivery; submissions MUST NOT choose streams and the emitter MUST NOT close them.
Delivery MUST read active runtime protocol without storing a copy.
Batch rendering MUST follow `specs/behavior/protocol.md`.
Text preparation MUST be independently overridable without replacing stream selection, writing, or flushing.
Output MAY depend on `core`, `runtime`, `protocol` and `subprocesses`.
Those modules MUST NOT depend on output.

Journal records MUST contain:

- text in `content`.
- timestamp.
- optional actor.
- JSON-compatible attributes.

Dictionary conversion MUST produce a fresh flattened mapping with common fields taking precedence and ISO timestamps.
Logic-cell journal conversion MUST be pure and raise an internal error identifying the concrete type when unsupported.
Journal-capable cells MUST create new semantic summaries and structured attributes from existing data independently of projections.
Uniform projection MUST NOT supply fallback conversion.
Cells prohibiting journaling, including generic content cells, MUST express that prohibition in their type and reject enabled construction.

Journal processors MUST consume records and return shared results independently of logic-cell projections.
Journal configuration MUST accept an optional `CommandTemplate` and create the corresponding processor.
The command processor MUST use `subprocesses` to substitute values from the record dictionary and run the command.
Emitters MUST accept a processor, default to no-op, and privately remember failed processing.
The stream emitter MUST handle failed processor results for both submission and explicit journaling under the [output delivery contract](../behavior/protocol.md#output-delivery).
The CLI MUST NOT infer processor state from error classes.
`output.errors` MUST own command configuration/execution failures.

Logic cells MUST carry independently overridable journal/warning flags, defaulting false and excluded from serialization.
Shared journal cells MUST provide:

- timestamp.
- actor.
- text in `content`.
- compact text/structured automation projections.
- journal default.

Consumers MAY extend fields/text projections.
Shared warning cells MUST provide warning metadata projections and warning default.
Their output implementations MUST belong to `protocol.output_cells`; cells/projections MUST remain delivery-free.

Shared test helpers MAY provide a collecting emitter and warning inspection for integrations.
