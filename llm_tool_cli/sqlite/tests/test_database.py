import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from contextvars import copy_context
from pathlib import Path

import pydantic
import pytest
from sqlite_utils import Database, Migrations

from llm_tool_cli import sqlite
from llm_tool_cli.config.tests.fixtures import project_settings, runtime_settings
from llm_tool_cli.core.entities import BaseEntity
from llm_tool_cli.core.errors import EnvironmentErrors
from llm_tool_cli.core.result import Err, Ok, Result
from llm_tool_cli.file_locks.errors import Timeout
from llm_tool_cli.paths import RelativeProjectPath
from llm_tool_cli.runtime import runtime_config
from llm_tool_cli.sqlite.errors import DatabaseError, InternalError
from llm_tool_cli.sqlite.tests.helpers import (
    committed_database,
    database_path,
    get_database,
    held_writer_lock,
    try_writer_lock,
)
from llm_tool_cli.tool_cache import errors as cache_errors

__all__ = ["project_settings", "runtime_settings"]

pytestmark = pytest.mark.usefixtures("runtime_settings", "project_settings")

STATE = RelativeProjectPath(Path("local data") / "records")
migrations = Migrations("records")


@migrations()
def create_items(db: Database) -> None:
    db.execute("""
        CREATE TABLE items (
            id INTEGER PRIMARY KEY,
            parent INTEGER REFERENCES items(id) DEFERRABLE INITIALLY DEFERRED
        )
        """)


def insert(db: Database) -> Result[None]:
    db.execute("INSERT INTO items (id) VALUES (1)")
    return Ok(None)


def ids(db: Database) -> Result[list[int]]:
    return Ok([row[0] for row in db.execute("SELECT id FROM items ORDER BY id")])


class TestScope:
    @pytest.mark.parametrize("writing", [False, True])
    def test_defers_setup_reuses_the_connection_and_closes_it(self, writing: bool) -> None:
        cache = runtime_config.get().cache
        with sqlite.scope(migrations, writing=writing):
            path = database_path()
            assert not cache.root.exists()
            db = sqlite.read(Ok).unwrap()
            assert get_database() == db
            assert path == cache.project_entry().unwrap() / "db.sqlite3"
            assert path.is_file()
            if writing:
                assert try_writer_lock(cache).is_err(Timeout)
            else:
                assert try_writer_lock(cache).is_ok()
            assert db.execute("PRAGMA journal_mode").fetchone() == ("wal",)
            assert db.execute("PRAGMA foreign_keys").fetchone() == (1,)

        with pytest.raises(sqlite3.ProgrammingError):
            db.execute("SELECT 1")

    def test_restores_outer_reader_snapshot_after_nested_writer_commits(self) -> None:
        with sqlite.scope(migrations, writing=False):
            assert sqlite.read(ids).unwrap() == []
            with sqlite.scope(migrations, writing=True):
                sqlite.write(insert).unwrap()
                assert sqlite.read(ids).unwrap() == [1]
            assert sqlite.read(ids).unwrap() == []
        with sqlite.scope(migrations, writing=False):
            assert sqlite.read(ids).unwrap() == [1]

    def test_persistent_project_data_survives_cache_cleanup(self, tmp_path: Path) -> None:
        cache = runtime_config.get().cache
        with sqlite.scope(migrations, writing=True, directory=STATE):
            sqlite.write(insert).unwrap()
        assert not cache.root.exists()
        assert (tmp_path / STATE / "db.sqlite3").is_file()
        with sqlite.scope(migrations, writing=False):
            assert sqlite.read(ids).unwrap() == []
        assert cache.clean_project().unwrap()
        with sqlite.scope(migrations, writing=False, directory=STATE):
            assert sqlite.read(ids).unwrap() == [1]

    @pytest.mark.parametrize("directory", [None, STATE])
    def test_writer_reserves_access_on_first_read_until_exceptional_exit(
        self, directory: RelativeProjectPath | None
    ) -> None:
        def compete() -> Result[list[int]]:
            with sqlite.scope(migrations, writing=True, directory=directory):
                return sqlite.read(ids)

        with ThreadPoolExecutor(max_workers=1) as pool:
            with (
                pytest.raises(RuntimeError, match="interrupted"),
                sqlite.scope(migrations, writing=True, directory=directory),
            ):
                assert sqlite.read(ids).unwrap() == []
                assert pool.submit(copy_context().run, compete).result().is_err(Timeout)
                sqlite.write(insert).unwrap()
                with sqlite.scope(migrations, writing=False, directory=directory):
                    assert sqlite.read(ids).unwrap() == [1]
                assert pool.submit(copy_context().run, compete).result().is_err(Timeout)
                raise RuntimeError("interrupted")
            assert pool.submit(copy_context().run, compete).result().unwrap() == [1]


class TestRead:
    def test_read_only_snapshot_rejects_sql_writes(self) -> None:
        with sqlite.scope(migrations, writing=False):
            assert sqlite.read(Ok).unwrap().conn.in_transaction
            (error,) = sqlite.read(insert).unwrap_err()
            assert isinstance(error, DatabaseError)
            assert isinstance(error.cause, sqlite3.OperationalError)
            assert "readonly" in error.reason
            assert sqlite.read(ids).unwrap() == []

    def test_reports_invalid_consumer_data_with_its_cause(self, tmp_path: Path) -> None:
        def decode(db: Database) -> Result[int]:
            (value,) = db.execute("SELECT 'private'").fetchone()
            return Ok(pydantic.TypeAdapter(int).validate_python(value))

        with sqlite.scope(migrations, writing=False, directory=STATE):
            (error,) = sqlite.read(decode).unwrap_err()
            assert isinstance(error, DatabaseError)
            assert isinstance(error.cause, pydantic.ValidationError)
            assert error.path == tmp_path / STATE / "db.sqlite3"
            assert error.reason.splitlines() == [error.reason]
            assert "private" not in error.reason
            assert len(error.reason) < len(str(error.cause))

    def test_preserves_callback_diagnostics(self) -> None:
        errors: EnvironmentErrors = [Timeout(path=Path("first"), timeout=0), Timeout(path=Path("second"), timeout=1)]
        with sqlite.scope(migrations, writing=False):
            assert sqlite.read(lambda db: Err(errors)).unwrap_err() == errors

    def test_propagates_unexpected_exceptions(self) -> None:
        def fail(db: Database) -> Result[None]:
            raise RuntimeError("unexpected failure")

        with sqlite.scope(migrations, writing=False), pytest.raises(RuntimeError, match="unexpected failure"):
            sqlite.read(fail)


class TestReadExisting:
    def test_absence_skips_callback_and_leaves_the_directory_absent(self, tmp_path: Path) -> None:
        with sqlite.scope(migrations, writing=False, directory=STATE):
            assert sqlite.read_existing(ids).unwrap() is None
            assert sqlite.read_existing(ids).unwrap() is None
            assert not (tmp_path / STATE).exists()
            assert sqlite.read(ids).unwrap() == []
            assert sqlite.read_existing(ids).unwrap() == []

    def test_reads_an_existing_database(self) -> None:
        with sqlite.scope(migrations, writing=True, directory=STATE):
            sqlite.write(insert).unwrap()
        with sqlite.scope(migrations, writing=False, directory=STATE):
            assert sqlite.read_existing(ids).unwrap() == [1]

    def test_missing_database_in_an_existing_cache_entry(self) -> None:
        root = runtime_config.get().cache.project_entry().unwrap()
        with sqlite.scope(migrations, writing=False):
            assert sqlite.read_existing(ids).unwrap() is None
        assert not (root / "db.sqlite3").exists()
        assert not (root / "write.lock").exists()

    def test_reports_an_existing_unusable_database(self, tmp_path: Path) -> None:
        path = tmp_path / STATE / "db.sqlite3"
        path.mkdir(parents=True)
        with sqlite.scope(migrations, writing=False, directory=STATE):
            (error,) = sqlite.read_existing(ids).unwrap_err()
        assert isinstance(error, DatabaseError)
        assert error.path == path
        assert isinstance(error.cause, sqlite3.DatabaseError)
        assert error.reason in error.format_message()
        assert str(path) in error.format_message()

    def test_rejects_writing_scope(self) -> None:
        with sqlite.scope(migrations, writing=True), pytest.raises(InternalError):
            sqlite.read_existing(ids)


class TestWrite:
    def test_programming_errors_propagate(self) -> None:
        def incorrect_bindings(db: Database) -> Result[None]:
            db.execute("INSERT INTO items (id) VALUES (?)", (1, 2))
            return Ok(None)

        with sqlite.scope(migrations, writing=True):
            with pytest.raises(sqlite3.ProgrammingError):
                sqlite.write(incorrect_bindings)
            assert sqlite.read(ids).unwrap() == []

    def test_returns_after_commit_and_leaves_no_transaction_between_writes(self) -> None:
        with sqlite.scope(migrations, writing=True):
            assert sqlite.write(insert).unwrap() is None
            assert not sqlite.read(Ok).unwrap().conn.in_transaction
            with sqlite.scope(migrations, writing=False):
                assert sqlite.read(ids).unwrap() == [1]

    def test_rejects_a_read_only_scope(self) -> None:
        with sqlite.scope(migrations, writing=False), pytest.raises(InternalError):
            sqlite.write(insert)

    def test_rejects_nested_writes_and_rolls_back_the_outer_transaction(self) -> None:
        def outer(db: Database) -> Result[None]:
            db.execute("INSERT INTO items (id) VALUES (2)")
            return sqlite.write(insert)

        with sqlite.scope(migrations, writing=True):
            with pytest.raises(InternalError):
                sqlite.write(outer)
            assert sqlite.read(ids).unwrap() == []
            sqlite.write(insert).unwrap()
        with sqlite.scope(migrations, writing=False):
            assert sqlite.read(ids).unwrap() == [1]

    @pytest.mark.parametrize("unwrap", [False, True])
    def test_rolls_back_failure_and_preserves_every_diagnostic(self, unwrap: bool) -> None:
        errors: EnvironmentErrors = [Timeout(path=Path("first"), timeout=0), Timeout(path=Path("second"), timeout=1)]

        def reject(db: Database) -> Result[None]:
            insert(db).unwrap()
            if unwrap:
                Err(errors).unwrap()
            return Err(errors)

        with sqlite.scope(migrations, writing=True):
            assert sqlite.write(reject).unwrap_err() == errors
            assert sqlite.read(ids).unwrap() == []
            sqlite.write(insert).unwrap()
        with sqlite.scope(migrations, writing=False):
            assert sqlite.read(ids).unwrap() == [1]

    def test_rolls_back_unexpected_callback_failure_and_preserves_earlier_commits(self) -> None:
        def interrupt(db: Database) -> Result[None]:
            db.execute("INSERT INTO items (id) VALUES (2)")
            raise RuntimeError("interrupted")

        with sqlite.scope(migrations, writing=True):
            sqlite.write(insert).unwrap()
            with pytest.raises(RuntimeError, match="interrupted"):
                sqlite.write(interrupt)
            assert sqlite.read(ids).unwrap() == [1]
        with sqlite.scope(migrations, writing=False):
            assert sqlite.read(ids).unwrap() == [1]

    def test_rolls_back_statement_failure(self) -> None:
        def duplicate(db: Database) -> Result[None]:
            insert(db).unwrap()
            return insert(db)

        with sqlite.scope(migrations, writing=True):
            (error,) = sqlite.write(duplicate).unwrap_err()
            assert isinstance(error, DatabaseError)
            assert isinstance(error.cause, sqlite3.IntegrityError)
            assert sqlite.read(ids).unwrap() == []

    def test_rolls_back_failed_commit_before_next_operation(self) -> None:
        def orphan(db: Database) -> Result[None]:
            db.execute("INSERT INTO items (id, parent) VALUES (2, 1)")
            return Ok(None)

        with sqlite.scope(migrations, writing=True):
            (error,) = sqlite.write(orphan).unwrap_err()
            assert isinstance(error, DatabaseError)
            assert isinstance(error.cause, sqlite3.IntegrityError)
            assert sqlite.read(ids).unwrap() == []
            sqlite.write(insert).unwrap()
        with sqlite.scope(migrations, writing=False):
            assert sqlite.read(ids).unwrap() == [1]


class TestState:
    def test_acquire__preserves_cache_failures(self) -> None:
        root = runtime_config.get().cache.root
        root.write_text("unrelated")
        with sqlite.scope(migrations, writing=True):
            (error,) = sqlite.read(ids).unwrap_err()
        assert isinstance(error, cache_errors.AccessFailed)
        assert error.path == root
        assert root.read_text() == "unrelated"

    @pytest.mark.parametrize("writing", [False, True])
    def test_get__setup_is_retried_only_in_a_fresh_scope(self, writing: bool) -> None:
        steps = Migrations("retry")
        calls = 0

        @steps()
        def create(db: Database) -> None:
            nonlocal calls
            calls += 1
            if calls == 1:
                raise sqlite3.OperationalError("transient failure")
            create_items(db)

        with sqlite.scope(steps, writing=writing):
            (failure,) = sqlite.read(ids).unwrap_err()
            assert isinstance(failure, DatabaseError)
            assert sqlite.read(ids).unwrap_err() == [failure]
            assert calls == 1
        with sqlite.scope(steps, writing=writing):
            assert sqlite.read(ids).unwrap() == []
            assert calls == 2


class TestOpenDatabase:
    @pytest.mark.parametrize("writing", [False, True])
    @pytest.mark.parametrize("initialized", [False, True])
    def test_follows_linked_database(self, tmp_path: Path, writing: bool, initialized: bool) -> None:
        destination = tmp_path / STATE / "db.sqlite3"
        destination.parent.mkdir(parents=True)
        if initialized:
            with sqlite.scope(migrations, writing=True, directory=STATE):
                sqlite.write(insert).unwrap()
        link = runtime_config.get().cache.project_entry().unwrap() / "db.sqlite3"
        link.symlink_to(destination)

        with sqlite.scope(migrations, writing=writing):
            assert sqlite.read(ids).unwrap() == ([1] if initialized else [])

        assert link.is_symlink()
        assert destination.is_file()
        with closing(sqlite3.connect(destination)) as connection:
            assert connection.execute("SELECT id FROM items").fetchall() == ([(1,)] if initialized else [])

    @pytest.mark.parametrize("wal", [False, True])
    def test_reader_completes_pending_setup_of_an_existing_database(self, wal: bool) -> None:
        path = runtime_config.get().cache.project_entry().unwrap() / "db.sqlite3"
        if wal:
            with sqlite.scope(Migrations("empty"), writing=True):
                sqlite.read(Ok).unwrap()
        else:
            sqlite3.connect(path).close()

        with sqlite.scope(migrations, writing=False):
            assert sqlite.read(ids).unwrap() == []
            db = sqlite.read(Ok).unwrap()
            assert db.execute("PRAGMA journal_mode").fetchone() == ("wal",)
            assert db.conn.in_transaction

    @pytest.mark.parametrize("existing", [False, True])
    def test_reader_must_lock_before_creating_or_migrating(self, existing: bool) -> None:
        path = database_path()
        if existing:
            with sqlite.scope(Migrations("empty"), writing=True):
                sqlite.read(Ok).unwrap()

        with held_writer_lock(runtime_config.get().cache) as lock_path, sqlite.scope(migrations, writing=False):
            (error,) = sqlite.read(ids).unwrap_err()
            assert isinstance(error, Timeout)
            assert error.path == lock_path == path.parent / "write.lock"
            assert error.timeout == 0
        if existing:
            with committed_database() as connection:
                assert connection.execute("SELECT name FROM sqlite_master WHERE name='items'").fetchall() == []
        else:
            assert not path.exists()


class TestWriter:
    @pytest.mark.parametrize("writing", [False, True])
    def test_reports_invalid_stored_data_without_retrying_migration(self, tmp_path: Path, writing: bool) -> None:
        class Record(BaseEntity):
            quantity: int

        steps = Migrations("validation")
        calls = 0

        @steps()
        def create(db: Database) -> None:
            db.execute("CREATE TABLE legacy AS SELECT 'private' AS quantity")

        @steps()
        def validate(db: Database) -> None:
            nonlocal calls
            calls += 1
            (quantity,) = db.execute("SELECT quantity FROM legacy").fetchone()
            Record.model_validate({"quantity": quantity})

        with sqlite.scope(steps, writing=writing, directory=STATE):
            (error,) = sqlite.read(Ok).unwrap_err()
            assert isinstance(error, DatabaseError)
            assert error.code == "sqlite_error"
            assert error.path == tmp_path / STATE / "db.sqlite3"
            assert isinstance(error.cause, pydantic.ValidationError)
            assert error.cause.errors()[0]["input"] == "private"
            assert error.reason.splitlines() == [error.reason]
            assert "quantity" in error.reason
            assert "private" not in error.reason
            assert len(error.reason) < len(str(error.cause))
            assert sqlite.read(Ok).unwrap_err() == [error]
            assert calls == 1


class TestConnection:
    def test_commits_successful_migrations_and_keeps_failed_step_pending(self) -> None:
        path = database_path()
        steps = Migrations("test")
        opened: list[Database] = []

        @steps()
        def first(db: Database) -> None:
            db.execute("CREATE TABLE first (id INTEGER PRIMARY KEY)")

        @steps()
        def second(db: Database) -> None:
            opened.append(db)
            db.execute("CREATE TABLE second (id INTEGER PRIMARY KEY)")
            raise sqlite3.OperationalError("migration failed")

        with sqlite.scope(steps, writing=True):
            (error,) = sqlite.read(ids).unwrap_err()
            assert isinstance(error, DatabaseError)
            assert isinstance(error.cause, sqlite3.OperationalError)
            assert error.reason == "migration failed"
            assert error.path == path
            with pytest.raises(sqlite3.ProgrammingError):
                opened[0].execute("SELECT 1")
        with committed_database() as connection:
            db = Database(connection, execute_plugins=False)
            assert "first" in db.table_names()
            assert "second" not in db.table_names()
            assert [step.name for step in steps.applied(db)] == ["first"]
            assert [step.name for step in steps.pending(db)] == ["second"]
