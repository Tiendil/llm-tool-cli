from typing import ClassVar

from llm_tool_cli.core.entities import ExitCode
from llm_tool_cli.core.errors import EnvironmentError as BaseEnvironmentError


class EnvironmentError(BaseEnvironmentError):
    """Expected failures in output delivery."""


class JournalCommandConfigInvalid(EnvironmentError):
    cli_exit_code: ClassVar[ExitCode] = ExitCode.configuration_error
    code: str = "journal_command_config_invalid"
    message: str = "Cannot prepare the journal command for this record ({error.details})"
    ways_to_fix: list[str] = ["Use a nonempty executable and reference available record fields with $name."]
    argument: str
    details: str


class JournalCommandFailed(EnvironmentError):
    code: str = "journal_command_failed"
    message: str = "Journal command failed: {error.details}"
    ways_to_fix: list[str] = ["Check the configured journal command and its arguments."]
    command: list[str]
    returncode: int | None
    details: str
