# Filesystem paths

## Goal of the document

This document describes shared path interpretation and filesystem-location selection.

## Scope

This specification applies to lexical path values and filesystem locations exposed by the library.
Application-specific artifact semantics, storage lifecycle, and process coordination are out of scope.

## Identifiers

A canonical project-path identifier MUST start with `@/` and identify a path at or below the project root.
The project root MUST be represented by `@/`; other identifiers MUST contain one or more non-empty `/`-separated segments after the prefix.
Canonical identifiers MUST NOT contain `.` or `..` segments.

Identifiers MAY refer to files, directories, or locations that do not yet exist.
Identifier validity MUST NOT depend on the target's kind or a filename extension.
Consumers own any additional target-kind, existence, or extension requirements.
Inputs with the same canonical identifier MUST identify the same project path.
Different canonical identifiers MUST remain distinct even when they point to the same file.

**Example:** `@/LICENSE`, `@/assets`, and `@/notes/Заметки проекта.md` are valid canonical identifiers, regardless of whether their targets exist.

## Identifier checks

A canonical-identifier check MUST return true exactly when the input is a string whose lexical normalization succeeds without changing its text.
It MUST return false for non-string inputs and for malformed or noncanonical strings, without reporting a failure diagnostic.
The check MUST NOT access the filesystem or depend on the current working directory.
It MUST NOT impose application-specific existence or filename-extension requirements.
Schema validation of a canonical identifier MUST apply the canonical-identifier check after ordinary schema string normalization, rather than normalizing the identifier's path components.

**Example:** `@/a/b` passes the check, while `@/a/../b` fails even though normalization can produce the valid identifier `@/b`.

## Standalone segments

Standalone path segments MUST represent one nonempty path component.

Accepting a standalone segment MUST NOT access the filesystem, expand home markers, or establish existence or containment.
Accepted segments MUST serialize as their string values.

Standalone segment validation MUST NOT alter canonical identifier normalization or component extraction, which preserve literal segment text under their own contracts.

## Relative project paths

Schema validation of relative project paths MUST accept relative filesystem paths and reject absolute paths or any `..` component.
Validation MUST remain lexical, without resolution, home expansion, filesystem inspection, or creation.
Accepted values MUST retain the filesystem path representation and serialize as path strings.

## Identifier components

Component extraction MUST accept an already canonical identifier and return its segments in order, excluding the `@/` prefix.
The root identifier MUST produce an empty sequence of components.
It MUST preserve every segment's text exactly and return the components directly, with no expected failure outcome for canonical inputs.
Callers MUST establish canonical form before extraction.
It MUST NOT access the filesystem or depend on the current working directory.

**Example:** `@/notes/Project Plan.md` produces the two components `notes` and `Project Plan.md`.
The backslash in `@/a\b/file` remains part of the first component.

## Normalization

Normalization MUST accept a textual identifier and either produce its canonical form or report an invalid-path failure.
Invalid input MUST NOT be treated as a successful operation with no identifier.

Normalization MUST require the `@/` prefix and accept the root identifier.
It MUST collapse redundant separators before path components, including extra separators immediately after the prefix.
It MUST reject trailing separators except for the root identifier itself.
It MUST remove `.` segments and use each `..` segment to remove the preceding remaining segment.
It MUST reject traversal above the root at any point, even if later segments would return below it.
It MUST normalize identifiers denoting only the root to `@/`.
It MUST preserve all other segment text exactly, including case and whitespace.
Backslashes and application syntax characters MUST be treated as ordinary segment text.

**Example:** `@/a/./b/../c` normalizes to `@/a/c`, while `@/a/../../c` is invalid because it traverses above the root.
Inputs `@/`, `@/.`, and `@/a/..` normalize to `@/`.
Inputs `@/a//b` and `@//a/b` normalize to `@/a/b`.
Inputs `@/a/` and `@//` are invalid because they have trailing separators.

Normalization MUST NOT access the filesystem or depend on the current working directory.
It MUST NOT expand home markers, require an existing target, or resolve symlinks.
A canonical identifier alone MUST NOT be treated as proof of filesystem containment.

## Mixed path normalization

Empty textual inputs MUST be rejected with an invalid-path failure whose `path` field is empty, regardless of the supplied directory base.
An empty input MUST NOT identify that base.
An explicit `.` MUST retain ordinary relative filesystem path semantics, and whitespace MUST NOT be removed from non-empty inputs.

**Example:** With root `/project` and directory base `/project/nested`, `""` is invalid while `.` produces `@/nested`.

Inputs starting with `@` MUST use [identifier normalization](#normalization) regardless of the root or directory base.

Other inputs MUST be interpreted as filesystem paths, with home markers expanded before resolution.
Absolute filesystem inputs MUST be resolved directly.
Relative paths MUST use the supplied directory base, which defaults to the project root.
A relative directory base MUST itself be relative to the process current working directory.
Callers that use a source file as the reference point MUST supply its containing directory as the base without rewriting the input into an identifier first.
The root and directory base MUST NOT undergo home expansion.

Filesystem paths MUST pass [containment](#filesystem-containment) before conversion to a canonical identifier.
Containment failures MUST identify the filesystem candidate formed after home expansion and base selection.

**Example:** With root `/home/user/project` and home directory `/home/user`, `~/project/file` produces `@/file`, while `~/elsewhere/file` fails containment.
The identifier `@/~/file` retains its literal `~` segment.
With an explicit base `/home/user/project/nested`, `file` produces `@/nested/file`; without that base it produces `@/file`.

## Mixed path resolution

Resolution MUST return an absolute path [within the supplied root](#filesystem-containment).
Rejected input MUST produce a failure rather than a successful absence.
Empty textual inputs MUST be rejected with an invalid-path failure whose `path` field is empty.

Inputs starting with `@` MUST use [root-anchored resolution](#root-anchored-resolution).
Other inputs MUST be interpreted as filesystem paths with home markers expanded before resolution.
Relative paths MUST use the project root as their base.
The root MUST NOT undergo home expansion.

Absolute filesystem inputs MUST be accepted by default.
Callers MUST be able to disable absolute filesystem inputs; this restriction MUST apply after home expansion and MUST NOT reject root-anchored identifiers.
An input rejected by this restriction MUST use the original textual input in its invalid-path diagnostic.
Lexical, home-expansion, and filesystem failures MUST preserve their respective diagnostics.

**Example:** With root and home directory `/project`, both `@/file` and `~/file` resolve to `/project/file` by default.
Disabling absolute filesystem inputs rejects `~/file`, while `@/file` and `file` remain accepted.
The identifier `@/~/file` resolves to `/project/~/file` without home expansion.

## Project-root resolution

Resolving a supplied filesystem root MUST produce an absolute path with symlinks and parent-directory segments resolved.
Relative roots MUST use the process current working directory as their base.
Resolution MUST NOT expand home markers or require the target to exist or be a directory.
Consumers MUST enforce any required existence or directory-kind constraints separately.

**Example:** With the working directory `/workspace`, a missing `project` root resolves to `/workspace/project`, while `~/project` resolves to `/workspace/~/project` without home expansion.

Root resolution MUST NOT establish containment of any project path.

## Path hashing

Callers MUST supply a resolved absolute filesystem path.
Hashing MUST work without filesystem access or an active project.
The hash MUST be the lowercase hexadecimal SHA-256 digest of the filesystem-encoded path after platform case normalization.
Project cache entries and project operation locks MUST use the same hash of the [resolved project root](#project-root-resolution).

## Root-anchored resolution

Resolution MUST join the [normalized identifier's components](#normalization) to the supplied absolute root.
The result MUST pass [containment](#filesystem-containment) without home expansion or filesystem access.

## Filesystem containment

Containment MUST compare absolute paths after collapsing `.` and `..` without following symlinks.
It MUST accept the root and its descendants and reject all other paths.
It MUST NOT inspect the target or require it to exist.

Relative filesystem paths MUST use the process current working directory as their base.
Callers that require another base MUST combine that base with the input before requesting containment resolution.
Containment resolution MUST NOT interpret `@/` identifiers or expand home markers.

**Example:** If `/project/docs` links to `/shared`, `/project/docs/a.md` becomes `@/docs/a.md`.
The direct path `/shared/a.md` is outside the project.

## Resolved path identifiers

Callers MUST supply an absolute root and a path already [checked for containment](#filesystem-containment) under that root.
Conversion MUST return the path relative to that root with an `@/` prefix and `/` separators, preserving all segment text.
The root itself MUST convert to `@/`.
It MUST return the identifier directly, with no expected failure outcome for inputs satisfying these preconditions.

Conversion MUST NOT access the filesystem or depend on the current working directory.

It MUST support files, directories, and missing targets without imposing existence or filename-extension requirements.

**Example:** A resolved path `/project/notes/Project Plan.md` under `/project` converts to `@/notes/Project Plan.md`.

## Glob patterns

Operations on glob patterns MUST be filesystem-independent.

Ordinary glob parsing MUST support relative and absolute path text and retain its supplied spelling.
Ordinary glob patterns MUST treat `@` and `~` as literal characters.
Ordinary glob normalization MUST apply POSIX path rules lexically and preserve wildcard and capture syntax in the retained components.

Project glob parsing MUST accept only nonempty project-root-anchored and root-relative patterns.
It MUST normalize path components to a canonical root-anchored spelling before validating the retained glob syntax.

Glob matching MUST use `/` as the separator and match case sensitively.
Within a segment, `*`, `?`, and bracket character classes MUST retain shell-style matching semantics.
Bracket escaping MUST allow literal wildcard characters, such as `[*]`, `[?]`, and `[[]`.
Backslashes MUST remain ordinary filename characters rather than escapes.
An unmatched `[` MUST be treated literally, and bracket classes MUST NOT span path separators.
`**` MUST match zero or more characters across path separators, including when embedded in a segment.
`**/` MUST also allow zero directory levels.
Hidden files and directories MUST be treated like ordinary entries, including when selected by wildcards.
All wildcards MUST support line breaks in filenames.

Patterns MAY define named captures using `{*name}` and `{**name}`.
Capture names MUST contain only ASCII letters, ASCII digits, and `_`, MUST NOT start with a digit, and MUST be unique within the pattern.
Malformed capture syntax, including an unclosed capture, MUST fail validation.
`{*name}` MUST capture zero or more characters inside one segment.
`{**name}` MUST capture zero or more characters across separators, including before a literal suffix.
`{**name}/` MUST also allow zero directory levels, exposing an empty string for an omitted directory capture.
Captures MUST be greedy, subject to matching the rest of the pattern.
Capture-name inspection MUST return the names declared by the parsed pattern without performing template substitution.

**Example:** `@/src/{**module_path}.py` matches `@/src/core/api.py` with `module_path` equal to `core/api`.
The pattern `@/src/{**package}/{*module}.py` matches `@/src/api.py` with an empty `package` and `module` equal to `api`.
The pattern `@/src/a**.py` matches both `@/src/a.py` and `@/src/a/nested.py`.

Normalized patterns MUST support comparison with captures omitted while preserving wildcard boundaries and the paths they match.
In this comparison, patterns that differ only in capture names or in which wildcards carry captures MUST compare equal.

**Example:** The normalized patterns `@/src/{**package}/{*module}.py` and `@/src/**/*.py` have equal matchers when captures are omitted.
The pattern `@/src/{*prefix}{*suffix}.py` retains two wildcards restricted to the same segment, so its matcher differs from the matcher for `@/src/**.py`.

Ordinary glob matching MUST compare the entire path text against the pattern.
Project glob matching MUST compare the entire canonical project identifier against the normalized project pattern.
Matching MUST NOT require the referenced target to exist.
A successful match MUST return capture values, including an empty mapping when the pattern has no captures.
A non-match MUST be distinguishable from a rejected pattern.

## File enumeration

Callers MUST supply a resolved [project root](#project-root-resolution) and a parsed [project glob](#glob-patterns) for file enumeration.
Enumeration MUST treat the root as a literal filesystem location.
Callers MAY reuse both inputs across enumerations, and each enumeration MUST reflect the current filesystem contents.

**Example:** The pattern `guides/../*.md` normalizes to `@/*.md` and enumerates root-level Markdown files without inspecting `guides`.

File enumeration MUST use the same matching grammar as identifier matching.
It MUST return unique canonical identifiers for existing regular files matching the pattern under the project root.
The pattern `**/*` MUST recursively select all regular files.
Enumeration MUST NOT expose captures as additional result data.
Files MUST be returned in lexicographic path-component order, with duplicates from recursive patterns removed.

Enumeration MUST follow file and directory symlinks even outside the root.
It MUST skip broken links and symlink loops.
During recursive matching, the search MUST skip directories already on the current branch.
If requested, the search MUST report those directory paths only after it succeeds.

**Example:** If `one` and `two` link to the same directory containing `a.md`, `**/*.md` finds both `@/one/a.md` and `@/two/a.md`.

Missing search locations and non-directory search prefixes MUST produce no matches.
Directories and other non-regular files MUST NOT appear in results.
Unreadable directories or other filesystem inspection failures MUST fail enumeration rather than produce a successful partial result.
Consumer-specific extension checks, configured search-directory order, and domain identifier checks remain consumer responsibilities.

## Filesystem path identifiers

Conversion MUST check [filesystem containment](#filesystem-containment) and return the normalized path's identifier.
Relative roots and paths MUST each use the process current working directory as their base; the supplied root MUST NOT implicitly become the base of a relative path.
Conversion MUST NOT:

- interpret `@/` identifiers.
- expand home markers.
- require an existing target.
- require a particular filesystem kind.

Failures MUST retain the diagnostics of the failed resolution or containment operation.

**Example:** With the working directory `/workspace`, a filesystem path `project/notes.md` and root `project` produce `@/notes.md`, while the path `notes.md` is outside that root.

## Tool storage locations

Cache and state location selection MUST accept an explicit canonical tool name under Application identity in `specs/behavior/cli.md`, independently of an active project or invocation.
Selection MUST produce an absolute resolved root without creating directories or requiring the root to exist.
Cache and state locations MUST remain independent so cache selection and cleanup cannot relocate project coordination.

### Cache roots

An explicit override MUST replace the entire default cache root.
Home markers MUST expand, and relative overrides MUST resolve against the caller-supplied working directory.
An unusable explicit override MUST fail without fallback.
Without an override, selection MUST use the platform's per-user cache location for the supplied tool name.
On Windows, the default MUST include the platform's `Cache` subdirectory to separate cache entries from locks.
Unavailable default discovery MAY fall back to `~/.cache/<tool-name>`.
Failures after selecting a location MUST NOT cause another location to be selected.

### State roots

State-location selection MUST use the platform's per-user application state directory for the supplied tool name.
Unavailable or non-absolute platform locations MUST fail without selecting an alternative coordination location.
Child paths MUST be relative and pass [containment](#filesystem-containment) under the state root.
Resolution MUST NOT create directories or require the child to exist.

## Errors

Normalization, resolution and project glob parsing MUST report rejected paths with one invalid-path diagnostic.
Its `path` field MUST contain the rejected input or, for containment failures, the supplied filesystem path.
Consumers MUST be able to distinguish the following without parsing messages:

- invalid paths.
- invalid glob syntax.
- resolution failures.
- enumeration failures.

Invalid glob syntax MUST produce one diagnostic with the originally supplied pattern in `pattern` and a description in `reason`.
Any original compilation exception MUST remain a private cause and MUST NOT appear in serialized diagnostics.

Filesystem failures that prevent root or containment resolution, including permission failures and loops during root resolution, MUST produce one resolution-failure diagnostic.
An inability to expand a home marker during mixed path normalization or resolution MUST use the same failure diagnostic.
Its `path` field MUST contain the supplied filesystem root for root resolution, the supplied filesystem path for containment resolution, or the original textual input for home expansion.
Its `reason` field MUST describe the resolution failure.
The original exception MUST be retained as a private cause and MUST NOT appear in serialized diagnostics.
Unexpected failures outside filesystem resolution MUST remain exceptions.

Filesystem failures during enumeration MUST produce one enumeration-failure diagnostic with the resolved root in `path` and a description in `reason`.
The original exception MUST remain a private cause and MUST NOT appear in serialized diagnostics.
