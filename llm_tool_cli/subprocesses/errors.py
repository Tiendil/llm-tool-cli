from datetime import timedelta

import pydantic

from llm_tool_cli.core import errors as core_errors


class EnvironmentError(core_errors.EnvironmentError):
    """Failures preparing or running an external command."""


class InvalidCommandArgument(EnvironmentError):
    code: str = "invalid_command_argument"
    message: str = "Invalid command argument at index {error.index} ({error.reason})."
    ways_to_fix: list[str] = ["Use strings without NUL and supply a value for each $name reference."]
    index: int
    reason: str


class CommandStartFailed(EnvironmentError):
    code: str = "command_start_failed"
    message: str = "Could not start the command ({error.reason})."
    ways_to_fix: list[str] = ["Check the executable, arguments and working directory."]
    reason: str


class CommandTimedOut(EnvironmentError):
    """Output captured before timeout is available to callers and omitted from diagnostics."""

    code: str = "command_timed_out"
    message: str = "The command exceeded its timeout of {error.timeout}."
    ways_to_fix: list[str] = ["Check the command or increase its timeout."]
    timeout: timedelta
    stdout: bytes = pydantic.Field(exclude=True, repr=False)
    stderr: bytes = pydantic.Field(exclude=True, repr=False)
