"""Inspect SQLite storage and simulate contention for the active project's cache."""

import sqlite3
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from contextvars import copy_context
from pathlib import Path

from sqlite_utils import Database

from llm_tool_cli import sqlite
from llm_tool_cli.config.project import project_config
from llm_tool_cli.core.result import Ok, Result
from llm_tool_cli.file_locks.tests.helpers import held_lock
from llm_tool_cli.paths import PathSegment, path_hash
from llm_tool_cli.runtime import runtime_config
from llm_tool_cli.tool_cache import ToolCache


def database_path() -> Path:
    """Locate the cached database without creating its directory."""
    return runtime_config.get().cache.root / "projects" / path_hash(project_config.get().project_dir) / "db.sqlite3"


def get_database() -> Database:
    """Get the active scope's connection, running ordinary database setup on first use."""
    return sqlite.read(Ok).unwrap()


@contextmanager
def committed_database() -> Iterator[sqlite3.Connection]:
    """Inspect an existing cached database through an independent read-only connection."""
    with closing(sqlite3.connect(database_path().as_uri() + "?mode=ro", uri=True)) as connection:
        yield connection


def try_writer_lock(cache: ToolCache) -> Result[None]:
    """Probe the cache writer lock from another thread to avoid reentrant acquisition."""

    def probe() -> Result[None]:
        with cache.project_lock(name=PathSegment("write"), timeout=0) as acquired:
            return acquired

    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(copy_context().run, probe).result()


@contextmanager
def held_writer_lock(cache: ToolCache) -> Iterator[Path]:
    """Hold the cache writer lock in a separate process and yield its path."""
    path = cache.project_entry().unwrap() / "write.lock"
    with held_lock(path):
        yield path
