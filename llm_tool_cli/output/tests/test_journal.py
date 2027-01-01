import datetime
import json
import os
import sys
from pathlib import Path

import pydantic
import pytest
from pytest_mock import MockerFixture

from llm_tool_cli.core.entities import ExitCode
from llm_tool_cli.core.errors import EnvironmentError
from llm_tool_cli.output.errors import JournalCommandConfigInvalid, JournalCommandFailed
from llm_tool_cli.output.journal import CommandJournalProcessor, JournalConfig, NoopJournalProcessor
from llm_tool_cli.protocol.journal import JournalRecord
from llm_tool_cli.protocol.logic_cells import EnvironmentErrorCell
from llm_tool_cli.protocol.logic_cells.journal import JournalCell


class TestNoopJournalProcessor:
    def test_process__accepts_record_without_output(self, capsys: pytest.CaptureFixture[str]) -> None:
        assert NoopJournalProcessor().process(JournalRecord(content="event")).is_ok()
        assert capsys.readouterr() == ("", "")


class TestCommandJournalProcessor:
    def test_process__preserves_literal_and_multiline_arguments(self, tmp_path: Path) -> None:
        target = tmp_path / "arguments.json"
        timestamp = datetime.datetime.now(datetime.UTC)
        cell = JournalCell(content="  first\nsecond\rthird  ", timestamp=timestamp)
        processor = CommandJournalProcessor(
            [
                sys.executable,
                "-c",
                "import json, pathlib, sys; pathlib.Path(sys.argv[1]).write_text(json.dumps(sys.argv[2:]))",
                str(target),
                "$content",
                "$timestamp",
                "$actor_id",
                "literal:$content",
                "{content}",
            ]
        )
        processor.process(cell.to_journal_record()).unwrap()
        assert json.loads(target.read_text()) == [
            "  first\nsecond\rthird  ",
            timestamp.isoformat(),
            "",
            "literal:$content",
            "{content}",
        ]

    def test_process__supports_error_cell_fields(self, tmp_path: Path) -> None:
        target = tmp_path / "code.txt"
        processor = CommandJournalProcessor(
            [
                sys.executable,
                "-c",
                "import pathlib, sys; pathlib.Path(sys.argv[1]).write_text(sys.argv[2])",
                str(target),
                "$code",
            ]
        )
        processor.process(
            EnvironmentErrorCell(error=EnvironmentError(code="failed", message="failure")).to_journal_record()
        ).unwrap()
        assert target.read_text() == "failed"

    @pytest.mark.parametrize(
        ("command", "argument"),
        [
            ([], ""),
            ([""], ""),
            (["$actor_id"], "$actor_id"),
            (["bad\x00path"], "bad\x00path"),
            (["tool", "bad\x00argument"], "bad\x00argument"),
            (["tool", "$"], "$"),
            (["tool", "$invalid"], "$invalid"),
        ],
    )
    def test_process__rejects_invalid_commands_without_executing_them(
        self, mocker: MockerFixture, command: list[str], argument: str
    ) -> None:
        run = mocker.patch("llm_tool_cli.output.journal.run_command")
        record = JournalRecord(content="test", attributes={"invalid": "bad\x00value"})

        (error,) = CommandJournalProcessor(command).process(record).unwrap_err()

        assert isinstance(error, JournalCommandConfigInvalid)
        assert error.argument == argument
        assert error.details
        run.assert_not_called()

    def test_process__disconnects_stdin_without_consuming_the_callers_input(self, tmp_path: Path) -> None:
        script = "import os\nraise SystemExit(0 if os.path.samefile(0, os.devnull) else 1)"
        processor = CommandJournalProcessor([sys.executable, "-c", script])
        source = tmp_path / "input"
        source.write_bytes(b"caller input")

        with os.fdopen(os.dup(0), "rb") as saved, source.open("rb") as stream:
            os.dup2(stream.fileno(), 0)
            try:
                processor.process(JournalRecord(content="test")).unwrap()
            finally:
                os.dup2(saved.fileno(), 0)
            assert stream.read() == b"caller input"

    def test_process__discards_binary_output_on_success(self, capfdbinary: pytest.CaptureFixture[bytes]) -> None:
        script = r"import sys; sys.stdout.buffer.write(b'\xff'); sys.stderr.buffer.write(b'\xfe')"
        processor = CommandJournalProcessor([sys.executable, "-c", script])

        processor.process(JournalRecord(content="test")).unwrap()

        assert capfdbinary.readouterr() == (b"", b"")

    def test_process__reports_start_failure_with_cause(self, tmp_path: Path) -> None:
        command = [str(tmp_path / "missing")]
        error = CommandJournalProcessor(command).process(JournalRecord(content="test")).unwrap_err()[0]
        assert isinstance(error, JournalCommandFailed)
        assert error.cli_exit_code == ExitCode.environment_error
        assert error.command == command
        assert error.returncode is None
        assert isinstance(error.cause, FileNotFoundError)
        assert error.details == str(error.cause)

    def test_process__reports_communication_failure_with_cause(self, mocker: MockerFixture) -> None:
        cause = OSError("pipe read failed")
        mocker.patch("llm_tool_cli.output.journal.run_command", side_effect=cause)
        processor = CommandJournalProcessor(["tool", "$content"])

        (error,) = processor.process(JournalRecord(content="test")).unwrap_err()

        assert isinstance(error, JournalCommandFailed)
        assert error.command == ["tool", "test"]
        assert error.returncode is None
        assert error.cause == cause
        assert error.details == str(cause)

    def test_process__replaces_invalid_utf8_in_failure_details(self) -> None:
        script = r"import sys; sys.stdout.buffer.write(b'\xff'); sys.stderr.buffer.write(b' bad \xfe '); sys.exit(7)"
        command = [sys.executable, "-c", script]

        (error,) = CommandJournalProcessor(command).process(JournalRecord(content="test")).unwrap_err()

        assert isinstance(error, JournalCommandFailed)
        assert error.returncode == 7
        assert error.details == "exit code 7; stderr: bad \ufffd"

    @pytest.mark.parametrize(
        ("stderr", "details"),
        [
            ("", "exit code 7"),
            ("  explanation  ", "exit code 7; stderr: explanation"),
            ("first\r\nsecond\rthird\n", "exit code 7; stderr: first\nsecond\nthird"),
        ],
    )
    def test_process__nonzero_exit_preserves_context(self, stderr: str, details: str) -> None:
        command = [sys.executable, "-c", "import sys; sys.stderr.write(sys.argv[1]); sys.exit(7)", stderr]
        error = CommandJournalProcessor(command).process(JournalRecord(content="test")).unwrap_err()[0]
        assert isinstance(error, JournalCommandFailed)
        assert error.returncode == 7
        assert error.command == command
        assert error.details == details

    @pytest.mark.parametrize(
        "attributes, expected",
        [
            ({"task_id": None}, ""),
            ({"task_id": "T-1"}, "T-1"),
            ({"task_id": "$content"}, "$content"),
            ({"task_id": 0}, "0"),
            ({"task_id": False}, "False"),
        ],
    )
    def test_process__substitutes_record_fields(
        self, tmp_path: Path, attributes: dict[str, pydantic.JsonValue], expected: str
    ) -> None:
        target = tmp_path / "argument.txt"
        processor = CommandJournalProcessor(
            [
                sys.executable,
                "-c",
                "import pathlib, sys; pathlib.Path(sys.argv[1]).write_text(sys.argv[2])",
                str(target),
                "$task_id",
            ]
        )
        processor.process(JournalRecord(content="event", attributes=attributes)).unwrap()
        assert target.read_text() == expected


class TestJournalConfig:
    @pytest.mark.parametrize(
        "command",
        [[], [""], ["tool", 1], ["tool", "bad\x00value"], ["tool", "$"], ["tool", "${name}"], ["$bad name"]],
    )
    def test_validation__rejects_invalid_command(self, command: list[object]) -> None:
        with pytest.raises(pydantic.ValidationError):
            JournalConfig.model_validate({"cmd": command})

    def test_processor__rejects_missing_record_fields_before_execution(self, mocker: MockerFixture) -> None:
        config = JournalConfig.model_validate({"cmd": ["tool", "$task_id"]})
        run = mocker.patch("llm_tool_cli.output.journal.run_command")

        (error,) = config.processor().process(JournalRecord(content="event")).unwrap_err()

        assert isinstance(error, JournalCommandConfigInvalid)
        assert error.cli_exit_code == ExitCode.configuration_error
        assert error.argument == "$task_id"
        assert "task_id" in error.details
        run.assert_not_called()

    def test_processor__defaults_to_noop(self) -> None:
        assert JournalConfig().processor().process(JournalRecord(content="event")).is_ok()

    def test_processor__uses_record_fields_without_declarations(self, tmp_path: Path) -> None:
        target = tmp_path / "arguments.json"
        config = JournalConfig(
            cmd=(
                sys.executable,
                "-c",
                "import json, pathlib, sys; pathlib.Path(sys.argv[1]).write_text(json.dumps(sys.argv[2:]))",
                str(target),
                "$content",
                "$custom_field",
                "$actor_id",
                " $content ",
                " after ",
            )
        )
        record = JournalRecord(content="event", attributes={"custom_field": " value "})
        config.processor().process(record).unwrap()

        assert json.loads(target.read_text()) == ["event", " value ", "", " $content ", " after "]
