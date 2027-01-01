import datetime
import json

import pydantic
import pytest

from llm_tool_cli.core.entities import ToolName
from llm_tool_cli.protocol import Protocol
from llm_tool_cli.protocol.logic_cells.journal import JournalCell
from llm_tool_cli.protocol.output_cells.base import RenderContext
from llm_tool_cli.protocol.tests.helpers import cell_payloads


class TestJournalCell:
    def test_to_journal_record__preserves_timestamp_and_subclass_fields(self) -> None:
        class EventCell(JournalCell):
            task_id: str | None = None

        cell = EventCell(content="  event  ", actor_id="  actor  ", task_id="T-1", is_warning=True)
        original = cell.model_dump()
        record = cell.to_journal_record()
        assert record.timestamp == cell.timestamp
        assert record.content == "  event  "
        assert record.actor_id == "  actor  "
        assert record.attributes == {"task_id": "T-1"}
        assert cell.model_dump() == original

    @pytest.mark.parametrize("protocol", list(Protocol))
    def test_render__preserves_multiline_text_and_emits_one_line(self, protocol: Protocol) -> None:
        content = "  first\nsecond\rthird\\n  "
        actor_id = "  actor\nname  "
        cell = JournalCell(content=content, actor_id=actor_id)
        context = RenderContext(index=0, total=1, tool_name=ToolName("test"))
        projection = cell.render(protocol)[0]
        rendered = projection.render(context).decode()
        assert cell.content == content
        assert cell.actor_id == actor_id
        assert len(rendered.splitlines()) == 1
        if protocol == Protocol.automation:
            record = json.loads(rendered)
            assert record["id"] == projection.short_id
            assert record["type"] == "journal"
            assert record["content"] == content
            assert record["actor_id"] == actor_id
            assert "is_journal" not in record
            assert "is_warning" not in record
        else:
            timestamp = (
                cell.timestamp.time().isoformat("seconds")
                if protocol == Protocol.human
                else cell.timestamp.isoformat()
            )
            assert rendered == timestamp + r" <  actor\nname  >   first\nsecond\rthird\\n  " + "\n"

    def test_render__automation_reserves_id_and_type_and_preserves_custom_fields(self) -> None:
        class TaskEvent(JournalCell):
            id: str
            type: str
            task_id: str

        cell = TaskEvent(id="custom", type="task", task_id="T-1", content="  event  ", is_warning=True)
        context = RenderContext(index=0, total=1, tool_name=ToolName("test"))
        records = [json.loads(cell.render(Protocol.automation)[0].render(context)) for _ in range(2)]

        assert records[0]["id"] != records[1]["id"]
        for record in records:
            assert datetime.datetime.fromisoformat(record.pop("timestamp")) == cell.timestamp
        expected = {"type": "journal", "actor_id": None, "content": "  event  ", "task_id": "T-1"}
        assert cell_payloads(records) == [expected, expected]

    def test_render__automation_keeps_generated_id_when_a_field_serializes_as_id(self) -> None:
        class AliasedEvent(JournalCell):
            model_config = pydantic.ConfigDict(serialize_by_alias=True)
            event_id: str = pydantic.Field(serialization_alias="id")

        cell = AliasedEvent(content="event", event_id="custom")
        context = RenderContext(index=0, total=1, tool_name=ToolName("test"))
        projection = cell.render(Protocol.automation)[0]
        assert json.loads(projection.render(context))["id"] == projection.short_id

    def test_render__absent_actor_and_empty_content(self) -> None:
        cell = JournalCell(content="")
        context = RenderContext(index=0, total=1, tool_name=ToolName("test"))
        for protocol in [Protocol.human, Protocol.llm]:
            assert "<->" in cell.render(protocol)[0].render(context).decode()
