import json
import os
import subprocess  # noqa: S404
import sys
from datetime import timedelta
from io import BytesIO
from pathlib import Path

import pytest
from pytest_mock import MockerFixture

from llm_tool_cli.subprocesses import CommandOutput, run_command
from llm_tool_cli.subprocesses.errors import CommandStartFailed, CommandTimedOut


class TestRunCommand:
    def test_inherits_the_working_directory_and_preserves_literal_arguments(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        script = "import json, os, sys\nprint(json.dumps([os.getcwd(), sys.argv[1:]]))"
        arguments = [" a b ", "", "$HOME", "*.py"]

        output = run_command([sys.executable, "-c", script, *arguments]).unwrap()

        assert output.returncode == 0
        assert json.loads(output.stdout) == [str(tmp_path), arguments]

    def test_overrides_only_the_requested_environment_variables_in_the_child(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("INHERITED", "one")
        monkeypatch.setenv("REPLACED", "two")
        monkeypatch.delenv("ADDED", raising=False)
        script = "import os\nprint(os.environ['INHERITED'], os.environ['REPLACED'], os.environ['ADDED'])"

        output = run_command(
            (sys.executable, "-c", script), env_overrides={"REPLACED": "three", "ADDED": "four"}
        ).unwrap()

        assert output == CommandOutput(stdout=b"one three four\n", stderr=b"", returncode=0)
        assert os.environ["REPLACED"] == "two"
        assert "ADDED" not in os.environ

    def test_preserves_both_byte_streams_and_the_return_code_on_nonzero_exit(self, tmp_path: Path) -> None:
        script = tmp_path / "read input.py"
        script.write_text(
            "import sys\n"
            "sys.stdout.buffer.write(sys.stdin.buffer.read())\n"
            "sys.stderr.buffer.write(b'\\xfe\\r\\n')\n"
            "sys.exit(7)"
        )

        result = run_command((sys.executable, script.name), cwd=tmp_path, stdin=b"\xff\0")

        assert result.unwrap() == CommandOutput(stdout=b"\xff\0", stderr=b"\xfe\r\n", returncode=7)

    @pytest.mark.parametrize(("stdin", "expected"), [(None, b"null"), (b"", b"pipe")])
    def test_distinguishes_disconnected_input_from_an_empty_request(
        self, tmp_path: Path, stdin: bytes | None, expected: bytes
    ) -> None:
        script = "import os, sys\nsys.stdout.write('null' if os.path.samefile(0, os.devnull) else 'pipe')"

        result = run_command((sys.executable, "-c", script), cwd=tmp_path, stdin=stdin, timeout=timedelta(seconds=5))

        assert result.unwrap() == CommandOutput(stdout=expected, stderr=b"", returncode=0)

    @pytest.mark.parametrize(("program", "cause"), [("./missing", FileNotFoundError), ("bad\x00path", ValueError)])
    def test_preserves_the_start_failure(self, tmp_path: Path, program: str, cause: type[Exception]) -> None:
        (error,) = run_command((program,), cwd=tmp_path).unwrap_err()

        assert isinstance(error, CommandStartFailed)
        assert isinstance(error.cause, cause)
        assert error.reason == str(error.cause)

    def test_empty_argument_sequence_reports_a_start_failure(self) -> None:
        (error,) = run_command([]).unwrap_err()

        assert isinstance(error, CommandStartFailed)
        assert error.reason

    @pytest.mark.parametrize(
        ("stdout", "stderr", "outputs_closed"), [(None, None, False), (b"partial\xff", b"error\xfe", True)]
    )
    def test_kills_the_process_and_preserves_the_timeout_and_partial_output(
        self, mocker: MockerFixture, stdout: bytes | None, stderr: bytes | None, outputs_closed: bool
    ) -> None:
        process = mocker.patch.object(subprocess, "Popen", autospec=True).return_value
        process.__enter__.return_value = process
        process.stdin = BytesIO()
        process.stdout = BytesIO()
        process.stderr = BytesIO()
        if outputs_closed:
            process.stdout.close()
            process.stderr.close()
        else:
            process.stdin.close()
        expired = subprocess.TimeoutExpired("tool", 1.5, output=stdout, stderr=stderr)
        process.communicate.side_effect = expired
        timeout = timedelta(milliseconds=1500)

        (error,) = run_command(("tool",), stdin=b"request", timeout=timeout).unwrap_err()

        assert isinstance(error, CommandTimedOut)
        assert error.timeout == timeout
        assert error.cause == expired
        assert (error.stdout, error.stderr) == (stdout or b"", stderr or b"")
        assert {"stdout", "stderr", "cause"}.isdisjoint(error.as_record())
        process.communicate.assert_called_once_with(b"request", timeout=1.5)
        process.kill.assert_called_once_with()
        process.__exit__.assert_called_once()

    def test_preserves_output_when_the_child_closes_both_streams_before_timing_out(self) -> None:
        script = (
            "import os, time\n"
            "os.write(1, b'out')\n"
            "os.write(2, b'err')\n"
            "os.close(1)\n"
            "os.close(2)\n"
            "time.sleep(5)"
        )
        timeout = timedelta(seconds=1)

        (error,) = run_command((sys.executable, "-c", script), timeout=timeout).unwrap_err()

        assert isinstance(error, CommandTimedOut)
        assert error.timeout == timeout
        assert isinstance(error.cause, subprocess.TimeoutExpired)
        assert (error.stdout, error.stderr) == (b"out", b"err")

    def test_kills_the_process_and_propagates_interruption(self, mocker: MockerFixture) -> None:
        process = mocker.patch.object(subprocess, "Popen", autospec=True).return_value
        process.__enter__.return_value = process
        process.communicate.side_effect = KeyboardInterrupt

        with pytest.raises(KeyboardInterrupt):
            run_command(("tool",))

        process.kill.assert_called_once_with()
        process.__exit__.assert_called_once()
