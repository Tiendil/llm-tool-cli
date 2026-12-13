import json
from decimal import Decimal
from pathlib import Path

import pytest

from llm_tool_cli.core.entities import ToolName
from llm_tool_cli.core.errors import EnvironmentError, error_scope
from llm_tool_cli.paths.errors import PathResolutionFailed
from llm_tool_cli.protocol import Protocol
from llm_tool_cli.protocol.logic_cells import EnvironmentErrorCell
from llm_tool_cli.protocol.output_cells import AutomationOutputCell, HumanErrorOutputCell, LLMOutputCell
from llm_tool_cli.protocol.output_cells.base import OutputCell, RenderContext
from llm_tool_cli.protocol.tests.helpers import assert_error_cells


class ContextFailure(EnvironmentError):
    path: Path
    labels: list[str]
    retryable: bool
    attempts: int
    detail: str | None
    amount: Decimal


class TestEnvironmentErrorCell:
    @pytest.mark.parametrize("label", ["", "read {path}"])
    def test_to_journal_record__keeps_structured_error_without_private_cause(self, label: str) -> None:
        with error_scope("project" if label else "", environment=True), error_scope(label, environment=True):
            error = ContextFailure(
                code="unavailable",
                message="{error.path}: failed",
                path=Path("/project"),
                labels=["first"],
                retryable=False,
                attempts=0,
                detail=None,
                amount=Decimal("1.5"),
            ).with_cause(OSError("private"))
        original = error.model_dump()
        record = EnvironmentErrorCell(error=error).to_journal_record()
        assert record.message == "/project: failed"
        expected: dict[str, object] = {
            "type": "error",
            "code": "unavailable",
            "path": "/project",
            "labels": ["first"],
            "retryable": False,
            "attempts": 0,
            "detail": None,
            "amount": "1.5",
        }
        if label:
            expected["scope"] = ["project", label]
        assert record.attributes == expected
        assert error.model_dump() == original

    @pytest.mark.parametrize(
        ("protocol", "output_type"),
        [
            (Protocol.human, HumanErrorOutputCell),
            (Protocol.llm, LLMOutputCell),
            (Protocol.automation, AutomationOutputCell),
        ],
    )
    def test_render__retains_typed_error_and_projects_serialized_context(
        self, protocol: Protocol, output_type: type[OutputCell]
    ) -> None:
        error = ContextFailure(
            code="unavailable",
            message="{error.path}: café\nTry again.",
            path=Path("/project"),
            labels=["one", "two"],
            retryable=False,
            attempts=0,
            detail=None,
            amount=Decimal("1.5"),
        ).with_cause(OSError("private"))
        original = error.model_dump()
        logic_cell = EnvironmentErrorCell(error=error)

        cells = logic_cell.render(protocol)

        assert isinstance(logic_cell.error, ContextFailure)
        assert logic_cell.error.path == Path("/project")
        assert len(cells) == 1
        cell = cells[0]
        assert isinstance(cell, output_type)
        assert cell.kind == "error"
        assert cell.media_type == "text/markdown"
        assert cell.content == "/project: café\nTry again."
        assert cell.meta == {
            "type": "error",
            "code": "unavailable",
            "path": "/project",
            "labels": ["one", "two"],
            "retryable": False,
            "attempts": 0,
            "detail": None,
            "amount": "1.5",
        }
        assert error.model_dump() == original
        assert logic_cell.error.model_dump() == original
        assert isinstance(logic_cell.error.cause, OSError)

    @pytest.mark.parametrize("protocol", list(Protocol))
    def test_render__uses_captured_scope_without_changing_guidance_or_metadata(self, protocol: Protocol) -> None:
        with error_scope("project", environment=True), error_scope("input {name}", environment=True):
            error = ContextFailure(
                code="unavailable",
                message="{error.path}: failed",
                ways_to_fix=["Check {error.path}."],
                path=Path("/project"),
                labels=["one"],
                retryable=False,
                attempts=0,
                detail=None,
                amount=Decimal("1.5"),
            )
        original = error.model_dump()

        with error_scope("rendering", environment=True):
            cell = EnvironmentErrorCell(error=error).render(protocol)[0]

        assert cell.content == "/project: failed\nScope: project > input {name}\nWay to fix: Check /project."
        assert cell.meta == {
            "type": "error",
            "code": "unavailable",
            "path": "/project",
            "labels": ["one"],
            "retryable": False,
            "attempts": 0,
            "detail": None,
            "amount": "1.5",
        }
        assert error.model_dump() == original

    @pytest.mark.parametrize("protocol", list(Protocol))
    def test_render__shows_scope_without_leading_newline_for_empty_message(self, protocol: Protocol) -> None:
        with error_scope("validation", environment=True):
            error = EnvironmentError(code="empty", message="")

        cell = EnvironmentErrorCell(error=error).render(protocol)[0]

        assert cell.content == "Scope: validation"
        assert cell.meta == {"type": "error", "code": "empty"}

    @pytest.mark.parametrize("scope", [(), ("project", "input {name}")])
    @pytest.mark.parametrize("message", ["", " \t\n ", "  {error.code} failed\n"])
    def test_render__automation_matches_shared_error_assertion(self, scope: tuple[str, ...], message: str) -> None:
        error = EnvironmentError(code="unavailable", message=message, scope=scope)
        cell = EnvironmentErrorCell(error=error).render(Protocol.automation)[0]
        context = RenderContext(index=0, total=1, tool_name=ToolName("test"))

        record = json.loads(cell.render(context))

        assert_error_cells([record], [error])

    def test_render__automation_preserves_path_diagnostic_whitespace(self) -> None:
        error = PathResolutionFailed(path="/project/ file ", reason="  access denied  ")
        cell = EnvironmentErrorCell(error=error).render(Protocol.automation)[0]
        context = RenderContext(index=0, total=1, tool_name=ToolName("test"))

        record = json.loads(cell.render(context))

        assert_error_cells([record], [error])
        assert record["path"] == "/project/ file "
        assert record["reason"] == "  access denied  "

    @pytest.mark.parametrize("protocol", list(Protocol))
    @pytest.mark.parametrize(
        ("guidance", "suffix"),
        [
            ([], ""),
            ([" Retry {error.code}. "], "\nWay to fix: Retry unavailable."),
            (
                [" Retry {error.code}. ", "Check configuration."],
                "\n\nWays to fix:\n\n- Retry unavailable.\n- Check configuration.",
            ),
        ],
    )
    def test_render__includes_formatted_guidance(self, protocol: Protocol, guidance: list[str], suffix: str) -> None:
        error = EnvironmentError(code="unavailable", message="Service unavailable", ways_to_fix=guidance)
        original = error.model_dump()

        cell = EnvironmentErrorCell(error=error).render(protocol)[0]

        assert cell.content == "Service unavailable" + suffix
        assert cell.meta == {"type": "error", "code": "unavailable"}
        assert error.model_dump() == original

    @pytest.mark.parametrize("protocol", list(Protocol))
    def test_render__recomputes_output_with_fresh_identifiers(self, protocol: Protocol) -> None:
        error = EnvironmentError(code="empty", message="")
        cell = EnvironmentErrorCell(error=error)

        first = cell.render(protocol)[0]
        second = cell.render(protocol)[0]

        assert first.id != second.id
        assert first.model_dump(exclude={"id"}) == second.model_dump(exclude={"id"})
        assert first.content == ""
        assert first.meta == {"type": "error", "code": "empty"}
