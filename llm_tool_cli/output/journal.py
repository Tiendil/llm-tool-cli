from collections.abc import Sequence
from typing import Protocol

from llm_tool_cli.core.entities import BaseEntity
from llm_tool_cli.core.result import Err, Ok, Result, unwrap_to_error
from llm_tool_cli.output.errors import JournalCommandConfigInvalid, JournalCommandFailed
from llm_tool_cli.protocol.journal import JournalRecord
from llm_tool_cli.subprocesses import CommandTemplate, resolve_arguments, run_command
from llm_tool_cli.subprocesses.errors import CommandStartFailed, InvalidCommandArgument


class JournalProcessor(Protocol):
    __slots__ = ()

    def process(self, record: JournalRecord) -> Result[None]: ...  # noqa: E704


class NoopJournalProcessor:
    __slots__ = ()

    def process(self, record: JournalRecord) -> Result[None]:
        return Ok(None)


class CommandJournalProcessor:
    """Forward record fields as whole arguments, without a shell or text flattening."""

    __slots__ = ("command",)

    def __init__(self, command: Sequence[str]) -> None:
        self.command = tuple(command)

    def _resolve_command(self, record: JournalRecord) -> Result[list[str]]:
        if not self.command:
            return Err([JournalCommandConfigInvalid(argument="", details="Configured command is empty.")])

        variables = {name: "" if value is None else str(value) for name, value in record.as_dict().items()}
        result = resolve_arguments(self.command, variables)
        if result.is_err():
            (error,) = result.unwrap_err()
            assert isinstance(error, InvalidCommandArgument)
            return Err([JournalCommandConfigInvalid(argument=self.command[error.index], details=error.reason)])
        if not result.unwrap()[0]:
            return Err([JournalCommandConfigInvalid(argument=self.command[0], details="The executable is empty.")])
        return result

    @unwrap_to_error
    def process(self, record: JournalRecord) -> Result[None]:
        args = self._resolve_command(record).unwrap()
        try:
            result = run_command(args)
        except OSError as exc:
            failure = JournalCommandFailed(command=args, returncode=None, details=str(exc))
            return Err([failure.with_cause(exc)])

        if result.is_err():
            (error,) = result.unwrap_err()
            # The argument list is nonempty and journal commands have no timeout.
            assert isinstance(error, CommandStartFailed) and error.cause is not None
            failure = JournalCommandFailed(command=args, returncode=None, details=error.reason)
            return Err([failure.with_cause(error.cause)])

        output = result.unwrap()
        if output.returncode:
            details = f"exit code {output.returncode}"
            if stderr := output.stderr_text.strip().replace("\r\n", "\n").replace("\r", "\n"):
                details += f"; stderr: {stderr}"
            return Err([JournalCommandFailed(command=args, returncode=output.returncode, details=details)])
        return Ok(None)


class JournalConfig(BaseEntity):
    """Optional external command forwarding."""

    cmd: CommandTemplate | None = None

    def processor(self) -> JournalProcessor:
        if self.cmd is None:
            return NoopJournalProcessor()
        return CommandJournalProcessor(self.cmd)
