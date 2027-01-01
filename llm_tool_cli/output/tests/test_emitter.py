import io
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Self

import pytest
from pytest_mock import MockerFixture

from llm_tool_cli.config.tests.fixtures import project_static_settings, runtime_settings
from llm_tool_cli.core.entities import ToolName
from llm_tool_cli.core.errors import ContextValueNotSet, EnvironmentError
from llm_tool_cli.core.result import Err, Ok, Result
from llm_tool_cli.core.settings import StaticConfig, static_config
from llm_tool_cli.core.tests.fixtures import isolated_settings
from llm_tool_cli.output import StreamOutputEmitter
from llm_tool_cli.output.errors import JournalCommandConfigInvalid, JournalCommandFailed
from llm_tool_cli.output.journal import JournalConfig
from llm_tool_cli.output.tests.helpers import CollectingEmitter
from llm_tool_cli.protocol import AggregationKey, Protocol
from llm_tool_cli.protocol.errors import InvalidMerge
from llm_tool_cli.protocol.journal import JournalRecord
from llm_tool_cli.protocol.logic_cells import ContentCell, EnvironmentErrorCell
from llm_tool_cli.protocol.logic_cells.base import LogicCell
from llm_tool_cli.protocol.logic_cells.journal import JournalCell
from llm_tool_cli.protocol.logic_cells.uniform import UniformCell
from llm_tool_cli.protocol.logic_cells.warning import WarningCell
from llm_tool_cli.protocol.output_cells import HumanOutputCell
from llm_tool_cli.protocol.output_cells.base import OutputCell, RenderContext
from llm_tool_cli.protocol.tests.helpers import cell_payloads
from llm_tool_cli.runtime import runtime_config

__all__ = ["isolated_settings", "project_static_settings", "runtime_settings"]
pytestmark = pytest.mark.usefixtures("project_static_settings", "runtime_settings")


class RecordingProcessor:
    def __init__(self, result: Result[None] = Ok(None)) -> None:
        self.records: list[JournalRecord] = []
        self.result = result

    def process(self, record: JournalRecord) -> Result[None]:
        self.records.append(record)
        return self.result


class PositionedOutputCell(OutputCell):
    def render(self, context: RenderContext) -> bytes:
        return f"{context.tool_name} {context.index}/{context.total}: {self.content}\n".encode()


class PositionedLogicCell(LogicCell):
    items: tuple[str, ...]

    def to_journal_record(self) -> JournalRecord:
        return JournalRecord(content="\n".join(self.items))

    def render_human(self) -> list[OutputCell]:
        return [PositionedOutputCell.build_markdown(kind="item", content=text) for text in self.items]

    def render_llm(self) -> list[OutputCell]:
        return []

    def render_automation(self) -> list[OutputCell]:
        return []


class GroupedCell(UniformCell):
    group: tuple[str, ...] = ()
    text: str

    def aggregation_key(self) -> AggregationKey:
        return AggregationKey(self.group)

    def merge(self, other: Self) -> Result[Self]:
        return Ok(self.replace(text=f"{self.text} + {other.text}"))

    def to_journal_record(self) -> JournalRecord:
        return JournalRecord(content=self.text)

    def _render(self, cell_type: type[OutputCell]) -> OutputCell:
        return cell_type.build_markdown(kind="item", content=self.text)


class UniqueCell(GroupedCell):
    def merge(self, other: Self) -> Result[Self]:
        return Ok(self)


class TestStreamOutputEmitter:
    def test_emit__keeps_identical_unkeyed_cells(self) -> None:
        stream = io.StringIO()
        emitter = StreamOutputEmitter(stream=stream)
        cell = ContentCell(kind="item", media_type="text/plain", content="same")

        emitter.emit([cell, cell]).unwrap()
        emitter.flush()

        assert stream.getvalue() == "same\n\nsame\n\n"

    @pytest.mark.parametrize("protocol", list(Protocol))
    def test_emit__merges_by_exact_class_and_key_at_first_position_across_calls(self, protocol: Protocol) -> None:
        stream = io.StringIO()
        emitter = StreamOutputEmitter(stream=stream)
        first = GroupedCell(text="first")
        other = GroupedCell(group=("other",), text="separate")
        once = UniqueCell(text="once")

        emitter.emit([first, other, once, first.replace(text="second")]).unwrap()
        emitter.emit([once.replace(text="ignored"), first.replace(text="third")]).unwrap()
        assert not stream.getvalue()
        with runtime_config.scope(runtime_config.get().replace(protocol=protocol)):
            emitter.flush()

        expected = ["first + second + third", "separate", "once"]
        text = stream.getvalue()
        if protocol == Protocol.automation:
            assert cell_payloads([json.loads(line) for line in text.splitlines()]) == [
                {"content": item} for item in expected
            ]
        elif protocol == Protocol.llm:
            assert text.count(" BEGIN--\n") == len(expected)
            assert [line for line in text.splitlines() if line in expected] == expected
        else:
            assert text == "".join(f"{item}\n\n" for item in expected)
        assert first.text == "first"

    @pytest.mark.parametrize("discard", [False, True], ids=["flush", "discard"])
    def test_emit__starts_fresh_groups_after_the_previous_batch(self, discard: bool) -> None:
        stream = io.StringIO()
        emitter = StreamOutputEmitter(stream=stream)
        emitter.emit([GroupedCell(text="first"), GroupedCell(text="second")]).unwrap()
        if discard:
            emitter.discard()
        else:
            emitter.flush()

        emitter.emit([GroupedCell(text="third"), GroupedCell(text="fourth")]).unwrap()
        emitter.flush()

        prefix = "" if discard else "first + second\n\n"
        assert stream.getvalue() == prefix + "third + fourth\n\n"

    def test_emit__only_ordinary_cells_participate_in_aggregation(self) -> None:
        stream = io.StringIO()
        processor = RecordingProcessor()
        emitter = StreamOutputEmitter(stream=stream, journal_processor=processor)
        ordinary = GroupedCell(text="result")
        warning = GroupedCell(text="warning", is_warning=True)
        journal = GroupedCell(text="progress", is_journal=True)
        both = GroupedCell(text="both", is_journal=True, is_warning=True)

        emitter.emit([ordinary, warning, journal, both, journal, both, warning, ordinary]).unwrap()
        assert stream.getvalue() == "progress\n\nprogress\n\n"
        emitter.flush()

        assert [record.content for record in processor.records] == ["progress", "both", "progress", "both"]
        assert stream.getvalue() == "progress\n\nprogress\n\nresult + result\n\nwarning\n\nboth\n\nboth\n\nwarning\n\n"

    @pytest.mark.parametrize(
        "errors",
        [
            [],
            [EnvironmentError(code="first", message="First"), EnvironmentError(code="second", message="Second")],
        ],
    )
    def test_emit__merge_failure_retains_the_buffer_and_skips_remaining_cells(
        self, mocker: MockerFixture, errors: list[EnvironmentError]
    ) -> None:
        stream = io.StringIO()
        processor = RecordingProcessor()
        emitter = StreamOutputEmitter(stream=stream, journal_processor=processor)
        emitter.emit([GroupedCell(text="first"), GroupedCell(text="second")]).unwrap()
        mocker.patch.object(GroupedCell, "merge", return_value=Err(errors))

        result = emitter.emit(
            [
                GroupedCell(group=("other",), text="accepted"),
                GroupedCell(text="rejected"),
                JournalCell(content="skipped"),
                GroupedCell(group=("last",), text="skipped"),
            ]
        )

        assert result.unwrap_err() == errors
        assert not processor.records
        assert not stream.getvalue()
        emitter.flush()
        assert stream.getvalue() == "first + second\n\naccepted\n\n"

    @pytest.mark.parametrize(
        "merged",
        [
            GroupedCell(group=("changed",), text="invalid"),
            UniqueCell(text="invalid"),
            GroupedCell(text="invalid", is_journal=True),
            GroupedCell(text="invalid", is_warning=True),
        ],
        ids=["changed-key", "changed-class", "journal", "warning"],
    )
    def test_emit__rejects_a_merge_that_changes_the_group(self, mocker: MockerFixture, merged: GroupedCell) -> None:
        stream = io.StringIO()
        emitter = StreamOutputEmitter(stream=stream)
        mocker.patch.object(GroupedCell, "merge", return_value=Ok(merged))

        with pytest.raises(InvalidMerge) as caught:
            emitter.emit([GroupedCell(text="first"), GroupedCell(text="second")])

        assert caught.value.details["cell_type"] == "GroupedCell"
        emitter.flush()
        assert stream.getvalue() == "first\n\n"

    def test_emit__propagates_unexpected_merge_failures(self, mocker: MockerFixture) -> None:
        emitter = StreamOutputEmitter(stream=io.StringIO())
        mocker.patch.object(GroupedCell, "merge", side_effect=ValueError("broken merge"))

        with pytest.raises(ValueError, match="broken merge"):
            emitter.emit([GroupedCell(text="first"), GroupedCell(text="second")])

    @pytest.mark.parametrize(
        "protocol, actor", [(Protocol.human, "human"), (Protocol.llm, "agent"), (Protocol.automation, "automation")]
    )
    def test_journal__uses_default_factory_and_protocol_actor(self, protocol: Protocol, actor: str) -> None:
        stream = io.StringIO()
        processor = RecordingProcessor()
        emitter = StreamOutputEmitter(stream=stream, journal_processor=processor)
        with runtime_config.scope(runtime_config.get().replace(protocol=protocol)):
            emitter.journal(content="  starting  ")
        (record,) = processor.records
        assert record.as_dict() == {
            "content": "  starting  ",
            "actor_id": actor,
            "timestamp": record.timestamp.isoformat(),
        }
        assert "  starting  " in stream.getvalue()

    @pytest.mark.parametrize("actor", [None, " worker "])
    def test_journal__custom_factory_receives_explicit_actor_at_each_call(self, actor: str | None) -> None:
        calls: list[tuple[str, str | None]] = []

        def factory(*, content: str, actor_id: str | None) -> JournalCell:
            calls.append((content, actor_id))
            return JournalCell(content=f"{len(calls)}: {content}", actor_id=actor_id)

        processor = RecordingProcessor()
        emitter = StreamOutputEmitter(stream=io.StringIO(), journal_factory=factory, journal_processor=processor)
        emitter.journal("first", actor_id=actor)
        emitter.journal("second", actor_id=actor)
        assert calls == [("first", actor), ("second", actor)]
        assert [record.content for record in processor.records] == ["1: first", "2: second"]
        assert [record.actor_id for record in processor.records] == [actor, actor]

    def test_emit__direct_cells_do_not_invoke_journal_factory(self) -> None:
        def factory(*, content: str, actor_id: str | None) -> JournalCell:
            raise AssertionError("factory must not run")

        emitter = StreamOutputEmitter(stream=io.StringIO(), journal_factory=factory)
        emitter.emit(
            [EnvironmentErrorCell(error=EnvironmentError(code="failed", message="failure"), is_journal=True)]
        ).unwrap()

    def test_journal__collecting_emitter_receives_the_cell_without_a_return_value(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        emitter = CollectingEmitter()
        journal: Callable[[str], object] = emitter.journal

        assert journal("starting") is None

        (event,) = emitter.cells
        assert isinstance(event, JournalCell)
        assert event.content == "starting"
        assert not capsys.readouterr().out

    @pytest.mark.parametrize("field", ["$content", "$task_id"])
    def test_journal__forwards_available_fields_and_warns_for_a_missing_field(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str], field: str
    ) -> None:
        target = tmp_path / "event.txt"
        script = "import pathlib, sys; pathlib.Path(sys.argv[1]).write_text(sys.argv[2])"
        config = JournalConfig(cmd=(sys.executable, "-c", script, str(target), field))
        emitter = StreamOutputEmitter(journal_processor=config.processor())

        emitter.journal("progress")
        immediate = capsys.readouterr().out
        assert "progress" in immediate and "Warning:" not in immediate
        emitter.flush()

        final = capsys.readouterr().out
        if field == "$content":
            assert target.read_text() == "progress"
            assert not final
        else:
            assert not target.exists()
            assert final.count("Warning:") == 1
            assert "task_id" in final

    def test_emit__command_failures_warn_once_and_preserve_the_submission(
        self, capsys: pytest.CaptureFixture[str], mocker: MockerFixture
    ) -> None:
        first = JournalCommandFailed(command=["tool"], returncode=7, details="destination unavailable")
        second = first.replace(details="second failure")
        processor = RecordingProcessor(Err([first, second]))
        emitter = StreamOutputEmitter(journal_processor=processor)
        event = WarningCell(message="original warning", is_journal=True)
        convert_later_event = mocker.spy(JournalCell, "to_journal_record")
        with runtime_config.scope(runtime_config.get().replace(protocol=Protocol.automation)):
            emitter.emit(
                [
                    WarningCell(message="earlier"),
                    event,
                    JournalCell(content="progress"),
                    ContentCell(kind="result", media_type="text/plain", content="completed"),
                ]
            ).unwrap()
            assert json.loads(capsys.readouterr().out)["content"] == "progress"
            emitter.flush()
            result, earlier, warning, original = cell_payloads(
                [json.loads(line) for line in capsys.readouterr().out.splitlines()]
            )
            assert result["content"] == "completed"
            assert earlier["message"] == "earlier"
            assert warning["type"] == "warning"
            message = warning["message"]
            assert isinstance(message, str)
            assert "forwarding stopped" in message
            assert first.details in message and second.details not in message
            assert original["message"] == event.message

        convert_later_event.assert_not_called()
        assert [record.content for record in processor.records] == [event.message]

    def test_emit__command_failure_does_not_hide_a_broken_stream(self, mocker: MockerFixture) -> None:
        failure = JournalCommandFailed(command=["tool"], returncode=None, details="unavailable")
        stream = io.StringIO()
        mocker.patch.object(stream, "write", side_effect=BrokenPipeError("closed stream"))
        emitter = StreamOutputEmitter(stream=stream, journal_processor=RecordingProcessor(Err([failure])))

        with pytest.raises(BrokenPipeError, match="closed stream"):
            emitter.journal("event")

    def test_emit__unexpected_processor_exception_propagates(self, mocker: MockerFixture) -> None:
        processor = RecordingProcessor()
        mocker.patch.object(processor, "process", side_effect=RuntimeError("broken processor"))
        stream = io.StringIO()
        emitter = StreamOutputEmitter(stream=stream, journal_processor=processor)

        with pytest.raises(RuntimeError, match="broken processor"):
            emitter.journal("event")
        emitter.flush()
        assert not stream.getvalue()

    @pytest.mark.parametrize(
        "errors",
        [
            [],
            [EnvironmentError(code="custom_failure", message="unavailable")],
            [JournalCommandConfigInvalid(argument="$missing", details="unknown field")],
            [
                JournalCommandFailed(command=["tool"], returncode=7, details="unavailable"),
                EnvironmentError(code="custom_failure", message="other failure"),
            ],
        ],
    )
    def test_emit__processor_failure_disables_forwarding_but_preserves_console_routing(
        self, capsys: pytest.CaptureFixture[str], errors: list[EnvironmentError]
    ) -> None:
        processor = RecordingProcessor(Err(errors))
        emitter = StreamOutputEmitter(journal_processor=processor)
        with runtime_config.scope(runtime_config.get().replace(protocol=Protocol.automation)):
            emitter.emit([JournalCell(content="first event"), JournalCell(content="second event")]).unwrap()
            assert [json.loads(line)["content"] for line in capsys.readouterr().out.splitlines()] == [
                "first event",
                "second event",
            ]
            emitter.discard()
            emitter.flush()
            warning = json.loads(capsys.readouterr().out)
            assert warning["type"] == "warning"
            assert "forwarding stopped" in warning["message"]
            if errors:
                assert errors[0].format_message() in warning["message"]

            emitter.journal("later event")
            emitter.emit(
                [
                    ContentCell(kind="result", media_type="text/plain", content="result"),
                    WarningCell(message="warning", is_journal=True),
                    JournalCell(content="last event"),
                ]
            ).unwrap()
            assert [json.loads(line)["content"] for line in capsys.readouterr().out.splitlines()] == [
                "later event",
                "last event",
            ]
            emitter.flush()

        result, retained = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
        assert result["content"] == "result"
        assert retained["message"] == "warning"
        assert [record.content for record in processor.records] == ["first event"]

    def test_emit__processor_failure_is_local_to_emitter(self) -> None:
        error = EnvironmentError(code="custom_failure", message="unavailable")
        processor = RecordingProcessor(Err([error]))
        first = StreamOutputEmitter(stream=io.StringIO(), journal_processor=processor)
        second = StreamOutputEmitter(stream=io.StringIO(), journal_processor=processor)
        first.journal("first")
        second.journal("second")
        assert [record.content for record in processor.records] == ["first", "second"]

    @pytest.mark.parametrize("journal", [False, True])
    def test_render__override_retains_buffering_and_stream_delivery(
        self, mocker: MockerFixture, capsys: pytest.CaptureFixture[str], journal: bool
    ) -> None:
        class CustomOutputEmitter(StreamOutputEmitter):
            def _render(self, cells: list[LogicCell]) -> str:
                return f"Batch of {len(cells)}\n"

        stream = io.StringIO()
        flush = mocker.spy(stream, "flush")
        emitter = CustomOutputEmitter(stream=stream)
        emitter.emit([JournalCell(content="result", is_journal=journal)]).unwrap()
        assert stream.getvalue() == ("Batch of 1\n" if journal else "")
        emitter.flush()
        emitter.flush()
        assert stream.getvalue() == "Batch of 1\n"
        flush.assert_called_once()
        assert not stream.closed
        assert capsys.readouterr() == ("", "")

    @pytest.mark.parametrize("protocol", list(Protocol))
    def test_emit__custom_stream_receives_journals_then_results_and_warnings(
        self, mocker: MockerFixture, capsys: pytest.CaptureFixture[str], protocol: Protocol
    ) -> None:
        stream = io.StringIO()
        flush = mocker.spy(stream, "flush")
        processor = RecordingProcessor()
        emitter = StreamOutputEmitter(stream=stream, journal_processor=processor)
        event = JournalCell(content="progress")
        with runtime_config.scope(runtime_config.get().replace(protocol=protocol)):
            emitter.emit(
                [
                    WarningCell(message="warning"),
                    ContentCell(kind="result", media_type="text/plain", content="completed"),
                    event,
                ]
            ).unwrap()
            assert "progress" in stream.getvalue()
            assert "completed" not in stream.getvalue()
            assert "warning" not in stream.getvalue()
            assert processor.records == [event.to_journal_record()]
            flush.assert_called_once()

            emitter.flush()
            delivered = stream.getvalue()
            assert delivered.index("progress") < delivered.index("completed") < delivered.index("warning")
            assert flush.call_count == 2
            emitter.flush()
            assert stream.getvalue() == delivered
            assert flush.call_count == 2
        assert not stream.closed
        assert capsys.readouterr() == ("", "")

    def test_emit__default_uses_current_stdout_at_delivery(self, mocker: MockerFixture) -> None:
        first = io.StringIO()
        second = io.StringIO()
        mocker.patch.object(sys, "stdout", first)
        emitter = StreamOutputEmitter()
        emitter.emit([ContentCell(kind="result", media_type="text/plain", content="completed")]).unwrap()
        mocker.patch.object(sys, "stdout", second)
        emitter.emit([JournalCell(content="progress")]).unwrap()
        emitter.flush()
        assert not first.getvalue()
        assert second.getvalue().index("progress") < second.getvalue().index("completed")

    @pytest.mark.parametrize("operation", ["write", "flush"])
    def test_flush__stream_failure_propagates_without_retry(self, mocker: MockerFixture, operation: str) -> None:
        stream = io.StringIO()
        failing_operation = mocker.patch.object(stream, operation, side_effect=OSError("delivery failed"))
        emitter = StreamOutputEmitter(stream=stream)
        emitter.emit([ContentCell(kind="result"), WarningCell(message="warning")]).unwrap()
        with pytest.raises(OSError, match="delivery failed"):
            emitter.flush()
        emitter.flush()
        failing_operation.assert_called_once()
        assert not stream.closed

    def test_emit__buffers_results_and_warnings_but_delivers_journals(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        processor = RecordingProcessor()
        emitter = StreamOutputEmitter(journal_processor=processor)
        first = ContentCell(kind="result", media_type="text/plain", content="first")
        event = JournalCell(content="progress")
        last = first.replace(content="last")
        with runtime_config.scope(runtime_config.get().replace(protocol=Protocol.automation)):
            emitter.emit(
                [WarningCell(message="warning one"), first, event, last, WarningCell(message="warning two")]
            ).unwrap()
            immediate = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
            assert [record["content"] for record in immediate] == ["progress"]
            assert processor.records == [event.to_journal_record()]
            emitter.flush()
            records = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
            assert [record["content"] for record in records[:2]] == ["first", "last"]
            assert [record["message"] for record in records[2:]] == ["warning one", "warning two"]
            emitter.flush()
            assert not capsys.readouterr().out
            assert processor.records == [event.to_journal_record()]

    @pytest.mark.parametrize("journal", [False, True])
    @pytest.mark.parametrize("warning", [False, True])
    def test_emit__flags_override_subclass_defaults(
        self, capsys: pytest.CaptureFixture[str], journal: bool, warning: bool
    ) -> None:
        processor = RecordingProcessor()
        emitter = StreamOutputEmitter(journal_processor=processor)
        cell = JournalCell(content="event", is_journal=journal, is_warning=warning)
        emitter.emit([cell]).unwrap()
        assert processor.records == ([cell.to_journal_record()] if journal else [])
        assert bool(capsys.readouterr().out) == (journal and not warning)
        emitter.flush()
        assert bool(capsys.readouterr().out) == (not journal or warning)

    def test_emit__journals_semantic_record_and_preserves_console_projection(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        cell = EnvironmentErrorCell(
            error=EnvironmentError(code="failed", message="failure", ways_to_fix=["Retry."]), is_journal=True
        )
        processor = RecordingProcessor()
        emitter = StreamOutputEmitter(journal_processor=processor)
        emitter.emit([cell]).unwrap()
        assert len(processor.records) == 1
        assert processor.records[0].content == "failure"
        assert processor.records[0].attributes == {"type": "error", "code": "failed"}
        assert "failure\nWay to fix: Retry." in capsys.readouterr().out

    @pytest.mark.parametrize(
        ("items", "expected"),
        [
            ([("café", "second"), (), ("third",)], "tool 0/3: café\ntool 1/3: second\ntool 2/3: third\n"),
            ([("only",)], "tool 0/1: only\n"),
            ([()], ""),
            ([], ""),
        ],
    )
    def test_flush__preserves_projection_order_and_supplies_complete_batch_context(
        self, capsys: pytest.CaptureFixture[str], items: list[tuple[str, ...]], expected: str
    ) -> None:
        emitter = StreamOutputEmitter()
        emitter.emit([PositionedLogicCell(items=values) for values in items]).unwrap()
        with static_config.scope(StaticConfig(tool_name=ToolName(" tool "))):
            emitter.flush()
        assert capsys.readouterr() == (expected, "")

    def test_flush__selects_protocol_at_delivery(self, capsys: pytest.CaptureFixture[str]) -> None:
        emitter = StreamOutputEmitter()
        emitter.emit([PositionedLogicCell(items=("hidden",))]).unwrap()
        with runtime_config.scope(runtime_config.get().replace(protocol=Protocol.llm)):
            emitter.flush()
        assert capsys.readouterr() == ("", "")

    @pytest.mark.parametrize("protocol", [Protocol.human, Protocol.llm])
    @pytest.mark.parametrize("custom_stream", [False, True])
    def test_flush__preserves_unicode_and_protocol_specific_text(
        self, capsys: pytest.CaptureFixture[str], protocol: Protocol, custom_stream: bool
    ) -> None:
        stream = io.StringIO()
        emitter = StreamOutputEmitter(stream=stream if custom_stream else None)
        emitter.emit([ContentCell(kind="message", media_type="text/plain", content="café 日本語")]).unwrap()
        with (
            runtime_config.scope(runtime_config.get().replace(protocol=protocol)),
            static_config.scope(StaticConfig(tool_name=ToolName(" tool "))),
        ):
            emitter.flush()
        captured = capsys.readouterr()
        text = stream.getvalue() if custom_stream else captured.out
        assert (captured.out if custom_stream else stream.getvalue()) == ""
        assert captured.err == ""
        assert "café 日本語" in text
        if protocol == Protocol.human:
            assert text == "café 日本語\n\n"
        else:
            assert text.startswith("--TOOL-CELL ")
            assert text.endswith(" END--\n")

    @pytest.mark.parametrize("name", ["first", "second"])
    def test_flush__automation_preserves_cells_and_ignores_name(self, name: str) -> None:
        stream = io.StringIO()
        emitter = StreamOutputEmitter(stream=stream)
        cell = ContentCell(kind="message", media_type="text/plain", content="café 日本語", meta={"type": "message"})
        original = cell.model_dump()
        with (
            runtime_config.scope(runtime_config.get().replace(protocol=Protocol.automation)),
            static_config.scope(StaticConfig(tool_name=ToolName(name))),
        ):
            emitter.emit([cell]).unwrap()
            emitter.flush()
            emitter.emit([cell]).unwrap()
            emitter.flush()
        first, second = [json.loads(line) for line in stream.getvalue().splitlines()]
        assert first.pop("id") != second.pop("id")
        assert first == second == {"type": "message", "content": "café 日本語"}
        assert cell.model_dump() == original
        assert stream.getvalue().endswith("\n")

    def test_flush__preserves_error_order_and_guidance(self, capsys: pytest.CaptureFixture[str]) -> None:
        emitter = StreamOutputEmitter()
        emitter.emit(
            [
                EnvironmentErrorCell(error=EnvironmentError(code="first", message="First", ways_to_fix=["Retry."])),
                EnvironmentErrorCell(error=EnvironmentError(code="second", message="Second")),
            ]
        ).unwrap()
        with runtime_config.scope(runtime_config.get().replace(protocol=Protocol.automation)):
            emitter.flush()
        records = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
        assert records[0].pop("id") != records[1].pop("id")
        assert records == [
            {"type": "error", "code": "first", "content": "First\nWay to fix: Retry."},
            {"type": "error", "code": "second", "content": "Second"},
        ]

    def test_flush__missing_initialization_writes_nothing(
        self, isolated_settings: None, capsys: pytest.CaptureFixture[str]
    ) -> None:
        emitter = StreamOutputEmitter()
        emitter.emit([ContentCell(kind="message")]).unwrap()
        with pytest.raises(ContextValueNotSet) as caught:
            emitter.flush()
        assert caught.value.details == {"name": "static_config"}
        assert capsys.readouterr() == ("", "")

    @pytest.mark.parametrize(
        ("last_output", "exception_type"),
        [(ValueError("bad render"), ValueError), (b"\xff", UnicodeDecodeError)],
    )
    def test_flush__render_or_decode_failure_writes_nothing(
        self,
        mocker: MockerFixture,
        capsys: pytest.CaptureFixture[str],
        last_output: bytes | Exception,
        exception_type: type[Exception],
    ) -> None:
        emitter = StreamOutputEmitter()
        emitter.emit([ContentCell(kind="first"), ContentCell(kind="last")]).unwrap()
        mocker.patch.object(HumanOutputCell, "render", side_effect=[b"first", last_output])
        with pytest.raises(exception_type):
            emitter.flush()
        assert not capsys.readouterr().out
        emitter.flush()
        assert not capsys.readouterr().out

    def test_emit__flushes_live_journal_stream(self, mocker: MockerFixture) -> None:
        flush = mocker.spy(sys.stdout, "flush")
        StreamOutputEmitter().emit([JournalCell(content="live")]).unwrap()
        flush.assert_called_once()
