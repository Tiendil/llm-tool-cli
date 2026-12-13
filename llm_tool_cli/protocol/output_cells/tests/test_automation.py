import json

import pydantic
import pytest

from llm_tool_cli.core.entities import ToolName
from llm_tool_cli.protocol.output_cells.automation import AutomationOutputCell
from llm_tool_cli.protocol.output_cells.base import RenderContext
from llm_tool_cli.protocol.output_cells.tests.make import cell
from llm_tool_cli.protocol.tests.helpers import cell_payloads


class TestAutomationOutputCell:
    def test_render__serializes_cell_as_sorted_json_line(self) -> None:
        formatted = cell(
            AutomationOutputCell,
        ).render(RenderContext(index=0, total=1, tool_name=ToolName("tool")))

        assert json.loads(formatted) == {
            "alpha": "first",
            "content": "Sample content.",
            "enabled": True,
            "id": "EjRWeBI0VniSNFZ4EjRWeA",
            "missing": None,
            "zeta": 2,
        }
        assert formatted == (
            b'{"alpha":"first","content":"Sample content.","enabled":true,'
            b'"id":"EjRWeBI0VniSNFZ4EjRWeA","missing":null,"zeta":2}\n'
        )

    @pytest.mark.parametrize("content", [None, ""])
    def test_render__serializes_missing_content_as_null(self, content: str | None) -> None:
        formatted = cell(AutomationOutputCell, content=content).render(
            RenderContext(index=0, total=1, tool_name=ToolName("tool"))
        )

        assert json.loads(formatted)["content"] is None

    def test_render__preserves_metadata_field_precedence(self) -> None:
        source = cell(AutomationOutputCell, content="Actual content", meta={"id": "metadata-id", "content": "ignored"})

        formatted = source.render(RenderContext(index=0, total=1, tool_name=ToolName("tool")))

        assert json.loads(formatted) == {"id": "metadata-id", "content": "Actual content"}

    def test_render__preserves_unicode_and_list_metadata(self) -> None:
        source = cell(
            AutomationOutputCell, content="日本語\nSecond line.", meta={"labels": ["一", "two"], "enabled": False}
        )

        formatted = source.render(RenderContext(index=0, total=1, tool_name=ToolName("tool")))

        assert json.loads(formatted) == {
            "id": source.short_id,
            "content": "日本語\nSecond line.",
            "labels": ["一", "two"],
            "enabled": False,
        }
        assert "日本語".encode() in formatted
        assert len(formatted.splitlines()) == 1

    def test_render__serializes_nested_record_as_json(self) -> None:
        source = AutomationOutputCell(
            kind="item",
            media_type=None,
            content=None,
            record={
                "path": "@/dir/item.txt",
                "entries": [{"title": "café", "values": [0.5, None, False]}, {}],
            },
        )

        formatted = source.render(RenderContext(index=0, total=1, tool_name=ToolName("tool")))

        assert cell_payloads([json.loads(formatted)]) == [
            {
                "path": "@/dir/item.txt",
                "entries": [{"title": "café", "values": [0.5, None, False]}, {}],
                "content": None,
            }
        ]
        assert len(formatted.splitlines()) == 1

    @pytest.mark.parametrize(("content", "expected"), [("  Actual  content.  ", "Actual  content."), (None, None)])
    def test_render__merges_metadata_record_and_content_in_precedence_order(
        self, content: str | None, expected: str | None
    ) -> None:
        source = AutomationOutputCell(
            kind="item",
            media_type="text/markdown",
            content=content,
            meta={"id": "metadata-id", "content": "metadata content", "entry": "simple", "label": "  padded  "},
            record={"id": "record-id", "content": "record content", "entry": {"nested": True}},
        )

        formatted = source.render(RenderContext(index=0, total=1, tool_name=ToolName("tool")))

        assert json.loads(formatted) == {
            "id": "record-id",
            "content": expected,
            "entry": {"nested": True},
            "label": "padded",
        }

    @pytest.mark.parametrize(
        "record",
        [
            ["entry"],
            {"entries": ("entry",)},
            {"entries": [object()]},
            {"entry": {1: "value"}},
            {"reading": float("inf")},
            {"reading": float("-inf")},
            {"reading": float("nan")},
        ],
        ids=["non-object", "tuple", "unsupported-object", "non-string-key", "positive-inf", "negative-inf", "nan"],
    )
    def test_model_validate__rejects_invalid_record_values(self, record: object) -> None:
        with pytest.raises(pydantic.ValidationError, match="record"):
            AutomationOutputCell.model_validate(
                {"kind": "item", "media_type": None, "content": None, "record": record}
            )
