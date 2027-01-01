import os
import subprocess  # noqa: S404
from collections.abc import Mapping, Sequence
from datetime import timedelta
from pathlib import Path

from llm_tool_cli.core.result import Err, Ok, Result
from llm_tool_cli.subprocesses.entities import CommandOutput
from llm_tool_cli.subprocesses.errors import CommandStartFailed, CommandTimedOut


def run_command(
    command: Sequence[str],
    *,
    cwd: Path | None = None,
    stdin: bytes | None = None,
    timeout: timedelta | None = None,
    env_overrides: Mapping[str, str] | None = None,
) -> Result[CommandOutput]:
    """Run an argument list directly and return both byte streams for any exit code.

    The child inherits the working directory and environment unless overridden.
    By default stdin is disconnected. Passing bytes, including b"", opens a pipe.
    Keep timeouts within 24 days to fit a 32-bit poll() wait. Omit the timeout
    for unlimited execution.

    Failure returns one CommandStartFailed or CommandTimedOut. Both retain the
    original exception when present. A timeout kills only the direct child
    and preserves any output captured so far.
    """
    if not command:
        return Err([CommandStartFailed(reason="The command is empty.")])

    try:
        process = subprocess.Popen(  # noqa: S603
            command,
            cwd=cwd,
            env=os.environ | env_overrides if env_overrides is not None else None,
            stdin=subprocess.DEVNULL if stdin is None else subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
    except (OSError, ValueError) as error:
        return Err([CommandStartFailed(reason=str(error)).with_cause(error)])

    with process:
        try:
            stdout, stderr = process.communicate(
                stdin, timeout=timeout.total_seconds() if timeout is not None else None
            )
        except subprocess.TimeoutExpired as error:
            assert timeout is not None
            return Err([_stop_timed_out_command(process, timeout, error)])
        except BaseException:
            # Stop the child before the context manager waits for it on interruption.
            process.kill()
            raise

    return Ok(CommandOutput(returncode=process.returncode, stdout=stdout, stderr=stderr))


def _stop_timed_out_command(
    process: subprocess.Popen[bytes], timeout: timedelta, error: subprocess.TimeoutExpired
) -> CommandTimedOut:
    process.kill()
    if all(pipe is None or pipe.closed for pipe in (process.stdin, process.stdout, process.stderr)):
        # A timeout in wait() omits the bytes that communicate() already read.
        stdout, stderr = process.communicate()
    else:
        # A descendant can keep an open pipe alive after the child exits.
        stdout, stderr = error.stdout or b"", error.stderr or b""
    return CommandTimedOut(timeout=timeout, stdout=stdout, stderr=stderr).with_cause(error)
