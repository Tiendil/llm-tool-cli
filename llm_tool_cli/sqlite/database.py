"""Lazy SQLite access for one command, with short transactions under a writer lock."""

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path
from typing import Never

import pydantic
from sqlite_utils import Database, Migrations

from llm_tool_cli.config.project import project_config
from llm_tool_cli.core.context import ContextValue
from llm_tool_cli.core.result import Err, Ok, Result, unwrap_to_error
from llm_tool_cli.file_locks import exclusive_lock
from llm_tool_cli.paths import PathSegment, RelativeProjectPath, ResolvedProjectPath, resolve_inside_project
from llm_tool_cli.runtime import runtime_config
from llm_tool_cli.sqlite import errors


class _State:
    __slots__ = ("database", "directory", "migrations", "path", "resources", "writing")

    path: Path

    def __init__(self, migrations: Migrations, *, writing: bool, directory: RelativeProjectPath | None) -> None:
        self.migrations = migrations
        self.writing = writing
        self.directory = directory
        self.resources = ExitStack()
        self.database: Result[Database | None] | None = None

    def get(self, *, existing_only: bool) -> Database | None:
        # A failed setup must never retry a migration in this scope. An absent
        # database can still be initialized by a subsequent ordinary read.
        if self.database is None:
            self.database = self._acquire(existing_only=existing_only)
        database = self.database.unwrap()
        if database is None and not existing_only:
            self.database = self._acquire(existing_only=False)
            return self.database.unwrap()
        return database

    @unwrap_to_error
    def _acquire(self, *, existing_only: bool) -> Result[Database | None]:
        if self.directory is None:
            root: Path = runtime_config.get().cache.project_entry().unwrap()
        else:
            project = project_config.get().project_dir
            root = resolve_inside_project(project / self.directory, project).unwrap()
        self.path = root / "db.sqlite3"
        try:
            if existing_only:
                try:
                    self.path.stat()
                except FileNotFoundError:
                    return Ok(None)
            return Ok(self.resources.enter_context(_open_database(self)))
        except sqlite3.ProgrammingError:
            raise
        except (OSError, sqlite3.DatabaseError, pydantic.ValidationError) as error:
            return self.failure(error)

    def failure(self, error: OSError | sqlite3.DatabaseError | pydantic.ValidationError) -> Result[Never]:
        if isinstance(error, pydantic.ValidationError):
            # Keep raw stored values and the full validation report in the private cause.
            detail = error.errors(include_input=False)[0]
            field = ".".join(map(str, detail["loc"])) or "value"
            reason = f"Invalid stored {field} ({detail['msg']})"
        else:
            reason = str(error)
        return Err([errors.DatabaseError(path=self.path, reason=" ".join(reason.splitlines())).with_cause(error)])


_state = ContextValue[_State]("sqlite")


@contextmanager
def scope(migrations: Migrations, *, writing: bool, directory: RelativeProjectPath | None = None) -> Iterator[None]:
    """Bind one lazy database through command completion, including output delivery.

    Omit directory for the active project's disposable cache. A project-relative
    directory selects persistent storage independent of the cache. Supply a
    stable set of transactional migrations and declare write intent up front.
    Retry a failed setup, including a busy writer lock, in a fresh scope.
    """
    state = _State(migrations, writing=writing, directory=directory)
    with _state.scope(state), state.resources:
        yield


@contextmanager
def _connection(path: Path, *, writing: bool) -> Iterator[Database]:
    target = path.as_uri() + ("?mode=rwc" if writing else "?mode=ro")
    with closing(sqlite3.connect(target, uri=True)) as connection:
        database = Database(connection, execute_plugins=False)
        database.execute("PRAGMA foreign_keys = ON")
        if not writing:
            database.execute("BEGIN")
        yield database


@contextmanager
def _writer(state: _State) -> Iterator[Database]:
    """Prepare a writable database under the same lock for readers and writers."""
    if state.directory is None:
        lock = runtime_config.get().cache.project_lock(name=PathSegment("write"), timeout=0)
    else:
        lock = exclusive_lock(ResolvedProjectPath(state.path.with_name("write.lock")), timeout=0)
    with lock as acquired:
        acquired.unwrap()
        with _connection(state.path, writing=True) as database:
            if database.execute("PRAGMA journal_mode = WAL").fetchone()[0] != "wal":
                raise sqlite3.OperationalError("SQLite could not enable write-ahead logging.")
            state.migrations.apply(database)
            yield database


@contextmanager
def _open_database(state: _State) -> Iterator[Database]:
    if not state.writing and state.path.exists():
        with _connection(state.path, writing=False) as database:
            wal = database.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
            if wal and not state.migrations.pending(database):
                yield database
                return

    # Close any outdated snapshot before taking the lock. A reader releases
    # the lock immediately after setup and opens a fresh snapshot.
    with _writer(state) as database:
        if state.writing:
            yield database
            return

    with _connection(state.path, writing=False) as database:
        yield database


@unwrap_to_error
def read[T](operation: Callable[[Database], Result[T]]) -> Result[T]:
    """Run a query and decode its rows inside the active database scope.

    Finish reading rows before returning. Pydantic validation in a database
    callback is for stored values. Validate other inputs before calling read.
    """
    state = _state.get()
    database = state.get(existing_only=False)
    assert database is not None
    try:
        return operation(database)
    except sqlite3.ProgrammingError:
        raise
    except (sqlite3.DatabaseError, pydantic.ValidationError) as error:
        return state.failure(error)


@unwrap_to_error
def read_existing[T](operation: Callable[[Database], Result[T]]) -> Result[T | None]:
    """In a reader scope, skip the callback and return Ok(None) for a missing database.

    A missing project directory stays absent. Cache access still verifies or
    prepares the entry. An existing database receives the usual setup.
    """
    state = _state.get()
    if state.writing:
        raise errors.InternalError("Use read() in a writing scope to reserve the database before reading.")
    if state.get(existing_only=True) is None:
        return Ok(None)
    return read(operation)


def write[T](operation: Callable[[Database], Result[T]]) -> Result[T]:
    """Commit one successful callback. Roll back on Err or an exception.

    The writer lock lasts until scope exit, including between transactions.
    Leave transaction control and connection cleanup to the scope. Compose
    related updates in one callback. Nested writes are an internal error.
    """
    if not _state.get().writing:
        raise errors.InternalError("A write requires a database scope with writing=True.")

    def transaction(database: Database) -> Result[T]:
        if database.conn.in_transaction:
            raise errors.InternalError("A write cannot start inside another transaction.")
        with database.atomic():
            result = operation(database)
            # Leave the transaction through an exception on Err. The read
            # boundary restores the original diagnostics after rollback.
            result.unwrap()
            return result

    return read(transaction)
