# Tool cache

## Goal of the document

This document describes cache entries, named locks and cleanup.

## Scope

This specification covers project and global caches on disk.
Applications decide what to cache and when to refresh it.

## Cache entries

Cache locations MUST follow the [cache root rules](./paths.md#cache-roots).
Each tool MUST have its own cache root separate from persistent state.
Selecting a root MUST NOT create storage or acquire locks.
An existing root accessed for cached data MUST be a directory.
Missing directories MUST be created only when an operation needs to store cache data.
Entry paths MUST satisfy [filesystem containment](./paths.md#filesystem-containment) under the cache root.

Each cache root MUST support two kinds of entries.

- `projects/<project-root-hash>/` MUST isolate each project by the [path hash](./paths.md#path-hashing) of its resolved root.
- `global/` MUST be shared across projects and accessible without an active project.

Each project operation MUST use the [active project](./config.md#project-scopes) at the time of the call.
Opening an entry MUST NOT lock it or create other entries.
Concurrent calls that create the same entry MUST return the same verified directory on success.
Reopening an entry MUST preserve its contents.
Opening an entry MUST follow symlinks to its directory or marker and return the entry path under the cache root.

The library MUST verify the `identity.toml` ownership marker against the entry's path relative to the cache root before reuse, replacement or deletion.
A directory name alone or a marker naming another entry MUST NOT establish ownership.
Opening a conflicting entry MUST fail without changing unrelated data.
Callers MUST preserve the marker and lock files.

Failed setup MAY leave partial data.
Ownership does not guarantee that cached data is complete or valid.
Callers MUST check the data before using it.

## Named locks

Each cache entry MUST support exclusive named locks.
Different files MUST have independent locks.
A symlink and its target MUST share the same lock.
Lock names MUST be [single path segments](./paths.md#standalone-segments).
The library MUST create or verify the entry before opening the lock file.
The file `<name>.lock` MUST stay [inside the entry](./paths.md#filesystem-containment).

The library MUST wait until the lock becomes available or the caller's timeout expires.
A zero timeout MUST fail immediately if the lock is busy.
Timeout errors MUST identify the lock file and timeout.
Waiting or failing to acquire a lock MUST leave cached data unchanged.

The same thread MUST be able to acquire a lock repeatedly.
The library MUST release the lock when the outermost scope exits, including on failure.
Process termination MUST release the lock.
A lock file alone MUST NOT block acquisition.

## Cleanup

Cleanup MUST operate locally without network access or application-specific payload processing.
Callers MUST be able to clean the active project's entry, the global entry or all entries, including those for deleted projects.
Global and full cleanup MUST work without an active project.
Cleanup MUST skip `projects/` if it is a symlink.
It MUST skip entries whose directory or `identity.toml` is a symlink.
It MUST remove all other verified entries in scope, including their lock files.
It MUST preserve the cache root and all other data.
It MUST NOT require loading configuration or inspecting entries outside that scope.
When removing an entry, cleanup MUST delete symlinks without following them.

Cleanup MUST NOT acquire or wait for locks.
Callers MUST wait until the selected entries are idle.
Cleanup MUST report whether it removed any entries.
If no entries match, cleanup MUST succeed without creating anything.
If inspection or deletion fails, cleanup MUST report the failure.
After a partial deletion, the diagnostic MUST warn that some data may be gone.
Callers MUST be able to retry cleanup of the remaining entries.

## Failures

Cache diagnostics MUST identify the effective root when it can be resolved and the affected entry or filesystem path when applicable.
Diagnostics MUST distinguish:

- an unavailable location.
- unsafe or conflicting cached data.
- an acquisition timeout.
- a deletion failure that may have left partial cleanup.

Filesystem diagnostics MUST retain their path and failure information.
Failures at a selected location MUST NOT silently select another cache root.
