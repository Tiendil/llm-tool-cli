from pathlib import Path

from llm_tool_cli.core import errors


class InternalError(errors.InternalError):
    """The caller used an operation outside its database scope's contract."""


class EnvironmentError(errors.EnvironmentError):
    """An expected SQLite failure."""


class DatabaseError(EnvironmentError):
    code: str = "sqlite_error"
    message: str = "Cannot use the SQLite database at {error.path} ({error.reason})."
    ways_to_fix: list[str] = [
        "Check the database path and permissions, including access to the containing directory.",
        "If the data is invalid, wait for all commands using this database to finish "
        "before restoring a known good SQLite backup.",
    ]
    path: Path
    reason: str
