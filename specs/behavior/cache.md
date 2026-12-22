# Tool cache

## Goal of the document

This document describes disposable cache storage, coordinated access, and cleanup at the library caller boundary.

## Scope

This specification applies to shared filesystem cache operations.
Application-specific payload validity, refresh policy, and command selection are out of scope.
Protection of subprocesses that outlive the process holding cache access is out of scope.

## Cache entries

Cache-root selection MUST follow Cache roots under Tool storage locations in `specs/behavior/paths.md`.
Each tool MUST have its own cache root separate from persistent state.
Supplying cache settings MUST NOT itself create storage or acquire exclusive access.
An existing root accessed for cached data MUST be a directory.
Missing directories MUST be created only when an operation needs to store cache data.
Entry acquisition MUST return a location satisfying Filesystem containment in `specs/behavior/paths.md`, using the selected cache root as the supplied root.

Each cache root MUST support two kinds of entries.

- `projects/<project-root-hash>/` MUST isolate each project by the [path hash](./paths.md#path-hashing) of its resolved root.
- `global/` MUST be shared across projects and accessible without an active project.

Acquiring an entry MUST NOT create other entries.
Callers MAY organize the contents freely but MUST preserve the reserved `identity.toml` marker.
Before reuse, replacement or removal, the library MUST verify ownership against the entry's root-relative location.
A matching directory name or a marker copied from another location MUST NOT establish ownership.
A conflict with unrelated content at a required entry location MUST fail without overwriting or deleting that content.
Data belonging to one identity MUST NOT satisfy a request for another.
Repeated acquisition of the same identity in the same cache MUST reuse its owned entry without replacing its contents.

Failed preparation MAY leave partial data.
Entry acquisition MUST establish storage ownership without claiming that caller-provided payloads are complete or valid.
Callers MUST establish payload validity before using cached content.

## Exclusive access

All operations using the same effective cache root MUST coordinate exclusive access across its entries.
Different effective cache roots MUST have independent coordination.
Entry acquisition MUST obtain exclusive access before inspecting or changing cached data and retain it throughout the caller's protected use.
Callers MUST retain protected access for the full lifetime of their use of cached data, including subprocess access while the holding process remains running.

Acquisition MUST honor the caller-supplied wait timeout and proceed if access becomes available within that period.
Expiration MUST fail with a diagnostic identifying the effective root and acquisition timeout.
Waiting for or failing to obtain exclusive access MUST NOT modify cached payloads.
Other acquisition failures MUST retain the applicable filesystem diagnostic information.

Normal completion, failure, or process termination MUST release exclusive access once protected use has ended, without requiring removal of stale coordination files.
Retained coordination data MUST NOT by itself indicate that the cache is in use.

**Example:** While one process uses an entry, another process cannot acquire a different entry under the same root.
Cleanup also waits for protected use to end, but retained coordination files alone do not block it.

## Cleanup

Cleanup MUST operate locally without network access or application-specific payload processing.
Callers MUST be able to target one resolved project root, the global entry alone, or all entries including those for deleted projects.
Cleanup MUST remove all verified entries in scope and preserve everything else.
It MUST NOT require loading configuration or inspecting entries outside that scope.
Cleanup MUST NOT follow symlinks within cached data to delete their targets.

If the root is absent, cleanup MUST succeed without creating the root or coordination data and indicate that no entries were removed.
For an existing root, cleanup MUST follow Exclusive access above before inspecting disposable data and retain that access until deletion ends.
Other processes using that root MUST NOT begin protected access to data being deleted.
Cleanup MUST report whether it removed any entries.
An empty selection MUST succeed without reporting a removal.
Cleanup MUST preserve the root and any coordination data needed for continued access.
Inspection or deletion failures MUST fail explicitly without reporting successful complete cleanup or selecting another root.
If deletion fails after removing some data, diagnostics MUST identify the possibility of partial cleanup rather than imply rollback.
Remaining owned data MUST remain eligible for a later cleanup attempt.

**Example:** Cleaning one project's entry twice reports a removal only the first time.
The global entry, other projects' entries, and unrelated notes remain available.

## Failures

Cache diagnostics MUST identify the effective root when it can be resolved and the affected entry or filesystem path when applicable.
Diagnostics MUST distinguish:

- an unavailable location.
- unsafe or conflicting cached data.
- an acquisition timeout.
- a deletion failure that may have left partial cleanup.

Filesystem diagnostics MUST retain their path and failure information.
Failures at a selected location MUST NOT silently select another cache root.
