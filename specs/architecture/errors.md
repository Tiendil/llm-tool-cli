# Error architecture

## Goal of the document

This document describes how library modules represent environment errors, internal exceptions, and warnings, and separate failure ownership from consumer presentation.

## Scope

This specification applies to failure handling in library capabilities and CLI integration boundaries.
Capability-specific error inventories and presentation formats are out of scope.

## Dictionary

- `fatal error` — a problem that prevents the requested operation from completing successfully.
- `non-fatal problem` — a problem discovered during an operation that does not prevent it from producing useful requested output.
- `error code` — a machine-readable identifier for an expected fatal error.
- `module environment-error root` — a module-owned base model that classifies its expected operational failures.
- `module internal-exception root` — a module-owned base exception that classifies its internal and technical failures.
- `exception boundary` — a module boundary with defined recovery, translation, or context-enrichment behavior for exceptions.
- `stored-state integrity failure` — an unexpected failure to validate or reconstruct persisted library-owned state according to its owning model.

## Failure ownership

Each capability MUST distinguish expected failures from successful outcomes in its documented public contract.
Expected fatal errors MUST be returned as `Result` values containing library-specific environment errors before they cross module boundaries.
Module-specific error types MUST be owned by the module that can explain the condition and provide the most useful context.
Callers MUST NOT need to parse human-readable message text to distinguish failures they are expected to handle.

Shared base error types MUST be owned by a common lower-level module that does not depend on CLI behavior or consumer presentation.
Production errors MUST NOT be defined in test modules.
Test-only error classes MAY be defined in test modules when they are required to verify error handling behavior.

Code SHOULD NOT define duplicate functions that differ only by error handling strategy, so each operation has one clear failure contract.

## Error hierarchies

The library MUST define a shared root exception named `InternalError` for internal and technical failures.
The root exception MUST inherit from `Exception` and MUST NOT inherit from Pydantic model classes.
Internal errors represent programming defects, violated invariants, or misuse of an internal interface.
They MUST NOT be converted into environment errors merely because they have a known exception type.

Expected operational failures MUST be represented by a shared Pydantic model named `EnvironmentError`.
The shared environment-error model MUST inherit from the shared base entity so it uses the common validation, copying, and JSON serialization behavior.
Environment errors MUST NOT inherit from `Exception`.
Each module that defines expected fatal errors MUST provide a module environment-error root derived from `EnvironmentError` or a parent module's environment-error root.
All expected fatal errors owned by that module MUST inherit from that root.
Internal exception roots MUST derive from the shared `InternalError` or a parent module's internal exception root.

The two hierarchies MUST remain independent and MUST NOT share a library-defined error base.
Module root names MUST identify their category as `InternalError` or `EnvironmentError`.
An unqualified `Error` MUST NOT serve as a root in either hierarchy.

Module roots in either hierarchy SHOULD be abstract classification classes and SHOULD NOT be instantiated directly when a more specific concrete error is available, so callers can distinguish concrete failure cases.
Intermediate abstract error classes MAY exist under a module root when a narrower classification is useful.
Each distinct expected failure case SHOULD have its own environment-error subclass so callers can handle failures by type.

Concrete error class names SHOULD be short and descriptive so callers can recognize the failure without inspecting its implementation.
They SHOULD omit redundant error-category suffixes when the shorter name remains clear from its ownership and base class.

## Results

Shared result infrastructure MUST belong to the core module and remain independent of capability-specific errors and presentation.
`Result[T]` MUST distinguish `Ok(value)` from `Err(errors)` while preserving the supplied payload.
Failures MUST contain `EnvironmentErrors`, a list of `EnvironmentError` values.
Operations with expected environment failures MUST use `Result[T]`.
Operations that do not have expected failure outcomes MAY return their ordinary value.
An expected failure MUST NOT be exposed through both an error result and a separate raised-exception channel of the same operation.

Independent validation failures discovered in one pass SHOULD be collected into one error list so callers can address them together.
Propagation MUST preserve existing error values unless translation adds domain meaning or implements recovery.
Package ownership alone MUST NOT require wrapping a returned error.

`UnwrapError` MUST expose a read-only `errors` property typed as `EnvironmentErrors`.
The property MUST return the original failure payload without copying the list or its error values, preserving order and allowing an empty list.
The exception MUST retain one payload source of truth.
If the payload is missing, is not a list, or contains a value outside the shared `EnvironmentError` hierarchy, the property MUST raise the original `UnwrapError` rather than normalize or partially recover the payload.

The `unwrap_to_error` decorator SHOULD be used when it makes composition of result-returning functions easier to follow.
It MUST convert only the technical `UnwrapError` raised by unsuccessful unwrapping back into `Err` with the original payload.
It MUST recover that payload through `UnwrapError.errors`, allowing malformed payload exceptions to propagate unchanged.
It MUST NOT hide arbitrary exceptions or misuse of error unwrapping on a successful result.
Callers MUST maintain compatibility between propagated error payloads and their declared return contracts.

An external callback boundary that cannot return `Result` MAY use `EnvironmentErrorsProxy` to carry expected error values.
The shared proxy MUST inherit from `InternalError` and carry the original `EnvironmentErrors` list without copying its values or changing their order.
It MUST remain distinct from result-unwrapping exceptions so callback recovery does not intercept unrelated internal failures.
Technical propagation exceptions MUST belong to the internal-exception hierarchy and MUST preserve the original failure category of their payloads.
That exception MUST be caught at the nearest controlled boundary and converted back into an error result.
Technical propagation exceptions MUST NOT escape a public result-returning operation during expected failure handling.

## Error scopes

The core MUST provide `error_scope(label, *, internal=False, environment=False)` as a context manager and as a decorator for synchronous functions.
Internal and environment errors MUST use independent execution-context-local stacks of strings in entry order, initially empty.
A scope with neither category selected MUST raise an internal error on entry without changing either stack.
A valid scope MUST append the trimmed label to each selected stack if nonempty and restore previous values on exit, including exceptional exit.

Environment errors MUST capture the active environment-error stack in `scope` at construction unless a scope is explicitly supplied.
Copies and propagation MUST preserve the captured scope.
Model JSON and native diagnostic records MUST serialize nonempty scopes as ordered string lists and omit empty scopes.
Scope rendering MUST belong to the protocol layer under the Environment-error cells contract in `specs/behavior/protocol.md`, independently of message templates and formatting.

At construction, internal errors MUST add a standard exception note only for a nonempty internal-error stack, prefixed with `Scope: ` and containing literal labels joined by ` > `.
The note MUST NOT change the exception message, arguments, details, or propagation behavior.

## Error data

### Internal exceptions

Internal exceptions MUST carry an exception message and MAY carry structured debugging context or technical propagation payloads through `details`.
The shared internal-exception base MUST shallow-copy the supplied details mapping while preserving its values.
Internal exception subclasses MAY declare a message template whose placeholders refer to keys in `details`.
When no explicit message is supplied, the shared base MUST format that template from `details`, or use the concrete exception class name when no template is declared.
An explicit message MUST take precedence and remain literal, including an empty message or text containing braces.
Internal-exception details MAY contain arbitrary Python objects and MUST NOT be treated as environment-error diagnostic records.
The shared internal-exception base MUST NOT define environment-error codes, corrective guidance, or diagnostic-record serialization.

### Environment errors

Environment errors MUST expose machine-readable error codes identifying failure kinds independently of message text.
Error codes MUST contain only:

- lowercase ASCII letters.
- ASCII digits.
- `_`.
- `.`.

Environment errors MUST declare their process exit status as inherited class policy, independently of the diagnostic code and any exit-code context from external commands.
Module roots and concrete error classes MAY override the shared default according to the categories in `specs/behavior/cli.md`.
Exit policy MUST NOT become per-instance model data or appear in serialized entities, diagnostic records, or cell metadata.

Environment errors MUST carry a human-readable message and MAY carry typed context fields so consumers can diagnose failures without implementation stack details.
Concrete environment-error classes MUST provide actionable corrective guidance through `ways_to_fix`, declared as a class default or inherited from a parent whose guidance applies to that failure.
Corrective guidance MUST NOT be embedded in diagnostic messages or context fields.
Error-producing call sites MUST supply only varying diagnostic context and MUST NOT construct or append corrective guidance.
Messages and corrective guidance MAY reference context through `{error.<field>}` formatting.
The shared environment-error model MUST remain independent of protocol-specific fields and rendering behavior.
Consumers MAY extend it with their own presentation metadata.
Environment-error context MUST contain values that can be rendered deterministically.
When context needs serialization, it SHOULD use plain JSON-compatible scalar and collection values so rendering does not depend on Python object representations.
Native diagnostic records MUST contain:

- `type`.
- `code`.
- the formatted `message`.
- serialized context fields.

The reserved record fields MUST take precedence over conflicting context fields.
Message templates and corrective guidance MUST NOT become context fields in those records.
An original exception retained for debugging MUST remain outside serialized diagnostic data.

## Exception boundaries

Code MUST catch an exception only when the boundary has defined recovery, translation, or context-enrichment behavior for that condition.
Recognizing an exception type alone is not sufficient reason to catch it.

A failure is expected only when it is part of the called operation's documented contract and the caller has a defined response.
Failures caused by any of the following MUST NOT be treated as expected merely because they use a known or library-specific exception type:

- programming defects.
- violated internal invariants.
- invalid persisted state.
- unexpected infrastructure failures.

Modules that call external systems MUST translate expected low-level failures into environment-error results at the nearest boundary that can provide useful library-level context.
External systems include:

- filesystem access.
- parsing.
- model validation.
- external command or service calls.

An expected low-level condition MUST have a defined response supported by at least one of the following:

- the module's behavior explicitly anticipates the condition.
- a third-party contract defines the condition as a normal outcome.
- the condition is a known recurring operational case that the developer has decided to handle.
- the caller can make a useful decision from a module-specific error.

Modules SHOULD NOT catch broad low-level exception classes solely to satisfy the translation rule, because doing so can misclassify unrelated failures as expected.
Unknown third-party failures SHOULD NOT be broadly normalized unless the boundary intentionally treats all failures of that operation as a recoverable outcome.
Expected service failures MUST be converted into module-specific environment errors when those failures are part of normal operation.
When an exception is translated, its cause SHOULD be preserved when useful for diagnosis.

Unexpected failures MAY propagate unchanged until the developer explicitly defines handling for that class of failure.
An external boundary MAY catch an unexpected exception to report it and translate it into the boundary's standard failure behavior.
This translation MUST NOT change whether the failure is expected or unexpected.
Translation of an unexpected failure MUST leave the operation failed and MUST NOT recover with a successful, empty, or fallback result.

A failure to validate or reconstruct persisted library-owned state according to its owning model MUST be treated as an unexpected stored-state integrity failure.

## Pydantic validation errors

Pydantic validation errors MUST NOT be exposed directly across high-level module boundaries for external input.
Modules that create Pydantic entities from external input MUST convert `pydantic.ValidationError` and other expected low-level validation failures into environment-error results at the nearest exception boundary with useful context.
This requirement also applies to user-provided configuration.
Validation failures while reconstructing persisted library-owned state MUST follow the stored-state integrity rule instead of being translated into expected input errors.

Pydantic validation errors MAY be used directly inside tests for low-level entity validation.

## Presentation boundaries

Library operations outside an explicitly documented output or CLI integration boundary MUST NOT:

- print errors.
- print warnings.
- select terminal formatting.
- terminate the process.

Error types MAY declare process exit codes through the shared core contract without depending on CLI implementation or performing output or process termination.
Lower-level modules and error types MUST NOT know about HTTP status codes.
Consumers own application-level handling and presentation unless they explicitly delegate it to a library capability.

A known error class alone MUST NOT make a failure part of a caller-correctable external error contract.
A boundary MAY report an unexpected stored-state integrity failure as a generic failure, but MUST NOT assign it a stable capability error code or present it as a condition the caller can correct.

The shared core MUST aggregate an environment-error list by returning the highest declared exit status, or success for an empty list.
Aggregation MUST preserve error values and their order and MUST NOT render output or terminate the process.
CLI boundaries MUST use the shared aggregation contract rather than maintaining mappings from error types to exit codes.
The shared CLI handling boundary MUST own validated unwrap-error recovery, ordered diagnostic emission through the configured emitter, and process termination. Error cells MUST use stdout by default in every protocol.
The shared CLI boundary MUST emit ordinary error cells without enabling journal delivery or invoking journal factories.
The emitter MUST retain journal-processing failure state based on the processor's failed result, independently of the returned error types, and skip further journal processing for its lifetime.
The CLI MUST NOT classify reported error types to infer that state.
The stream emitter MUST turn a failed journal processor result into a warning under the [output delivery contract](../behavior/protocol.md#output-delivery).
This recovery MUST NOT apply to configuration loading, ordinary cell merges or unexpected exceptions.
Consumers MUST retain their runtime cleanup responsibilities without keeping resources alive solely for shared error reporting.
Warnings alone MUST NOT cause a non-zero CLI exit code.

## Non-fatal problems

A non-fatal problem MUST be distinguished from failure to produce the requested valid result.
Warnings represent non-fatal problems discovered while processing a request.
Warnings MUST be used only when processing can continue and the operation can still produce useful requested output.
Warnings MUST NOT be used for invalid command line arguments, invalid configuration that prevents loading, or operation failures that prevent producing a valid result.
Warnings MUST NOT disguise an unusable result as successful.
Code that produces warnings SHOULD include enough context for the consumer to explain the problem.

Warnings MUST be represented by logic cells submitted to the independently scoped shared output emitter.
The emitter MUST collect warnings in insertion order without deduplication and deliver them after ordinary results, or after reported environment errors when execution fails.
Warnings MUST NOT require a separate global storage or snapshot in a result cell.

## Other exception types

Other exception types MAY be used when required by a Python protocol or third-party interface, including Pydantic validator hooks.
This allowance MUST NOT bypass the translation of expected failures at high-level module boundaries.

`NotImplementedError` MAY be used as a temporary placeholder only while implementation is in progress.
Before a change is considered complete, temporary `NotImplementedError` usages SHOULD be replaced with implemented behavior or an appropriate internal error so incomplete behavior does not become a permanent failure contract.

## Assertions

Assertions MAY express invariants already guaranteed by typed interfaces or earlier control flow.
Assertions MUST NOT replace validation of external input or handling of expected environment failures.
