# SQLite project databases

## Goal of the document

This document describes how commands share a project's SQLite database.

## Scope

This contract covers SQLite access for the active project.
Applications define their own schemas and records.

## Location and lifetime

By default, `db.sqlite3` and `write.lock` MUST share the project's [cache entry](./cache.md#cache-entries).
Callers MAY place both files in a persistent [project-relative directory](./paths.md#relative-project-paths) instead.
Cache selection and cleanup MUST leave that directory unchanged.

Callers MUST declare whether the command can write and supply an ordered set of transactional migrations with stable names.
The library MUST wait until the first operation to access storage.
It MUST reuse one connection for queries and release all resources when the scope ends, even on failure.

## Database setup

Ordinary reads and writes MUST create a missing database.
Before running a callback, the library MUST apply pending migrations in order.
Each migration MUST commit with its completion record or remain pending without undoing earlier commits.
After an expected setup failure, later operations in the same scope MUST return that failure without retrying.

Readers MAY ask to open an existing database only.
If the database exists, normal setup MUST apply.
Otherwise the read MUST succeed with no value and skip the callback.
It MUST NOT create the database, lock file or persistent directory, though it MAY prepare a cache entry.
An ordinary read later in the same scope MUST still create the database.

## Coordination

Connections MUST enforce foreign keys.
The database MUST use write-ahead logging (WAL) so readers can see committed data during writes.
Attempts to acquire a busy writer lock MUST fail immediately.

A writer MUST acquire the exclusive lock before opening the database, even if it reads first.
It MUST hold the lock until the connection closes, including between transactions.

A reader MUST use one read-only snapshot for all queries.
It MUST take the writer lock only to create the database, enable WAL or apply migrations.
It MUST close any earlier snapshot before locking and recheck which steps are pending under the lock.
It MUST release the lock before running the read callback.

## Transactions

Read callbacks MUST only query data.
Callbacks MUST consume their rows before returning and leave transaction control to the library.
Writes MUST run in a writer scope and MUST NOT nest inside another transaction.
Each write MUST commit before reporting success.
A failed result, exception or failed commit MUST roll back only the current write.
The library MUST NOT leave a write transaction open between operations.

## Errors

The library MUST preserve diagnostics from callbacks, the [cache](./cache.md) and locks.
For expected database errors or invalid stored values, it MUST report `sqlite_error` with the database path and reason.
It MUST keep the original exception as a private cause.
Programming errors and other unexpected exceptions MUST propagate.
