import sys
from types import EllipsisType
from typing import Protocol, TextIO

from llm_tool_cli.core import settings
from llm_tool_cli.core.context import ContextValue
from llm_tool_cli.core.result import Ok, Result, unwrap_to_error
from llm_tool_cli.output.journal import JournalProcessor, NoopJournalProcessor
from llm_tool_cli.protocol import AggregationKey
from llm_tool_cli.protocol import Protocol as OutputProtocol
from llm_tool_cli.protocol.errors import InvalidMerge
from llm_tool_cli.protocol.logic_cells.base import LogicCell
from llm_tool_cli.protocol.logic_cells.journal import JournalCell
from llm_tool_cli.protocol.logic_cells.warning import WarningCell
from llm_tool_cli.protocol.output_cells.base import RenderContext
from llm_tool_cli.runtime import runtime_config

type _AggregationGroup = tuple[type[LogicCell], AggregationKey]


class JournalCellFactory(Protocol):
    __slots__ = ()

    def __call__(self, *, content: str, actor_id: str | None) -> JournalCell: ...  # noqa: E704


class OutputEmitter(Protocol):
    __slots__ = ()

    def emit(self, cells: list[LogicCell]) -> Result[None]: ...  # noqa: E704

    def journal(self, content: str, *, actor_id: str | None | EllipsisType = ...) -> None:
        """Report progress without making the caller handle forwarding failures."""
        ...

    def flush(self) -> None: ...  # noqa: E704

    def discard(self) -> None:
        """Discard pending ordinary results, retaining warnings for failure reporting."""
        ...


output = ContextValue[OutputEmitter]("output")


class StreamOutputEmitter:
    """Deliver journals now, then buffered results and warnings at finalization."""

    __slots__ = (
        "_cells",
        "_aggregation_index",
        "_warnings",
        "_stream",
        "_journal_failed",
        "journal_processor",
        "journal_factory",
    )

    def __init__(
        self,
        *,
        stream: TextIO | None = None,
        journal_processor: JournalProcessor | None = None,
        journal_factory: JournalCellFactory = JournalCell,
    ) -> None:
        self._stream = stream
        self.journal_processor = journal_processor if journal_processor is not None else NoopJournalProcessor()
        self.journal_factory = journal_factory
        # A processor failure disables forwarding for this emitter's lifetime.
        self._journal_failed = False
        self._cells: list[LogicCell] = []
        self._aggregation_index: dict[_AggregationGroup, int] = {}
        self._warnings: list[LogicCell] = []

    def journal(self, content: str, *, actor_id: str | None | EllipsisType = ...) -> None:
        """Report progress immediately. A forwarding failure queues one warning."""
        if actor_id is ...:
            protocol = runtime_config.get().protocol
            actor_id = "agent" if protocol == OutputProtocol.llm else protocol.value
        # Only ordinary cells can fail to merge. Journal cells never merge.
        self.emit([self.journal_factory(content=content, actor_id=actor_id)]).unwrap()

    @unwrap_to_error
    def emit(self, cells: list[LogicCell]) -> Result[None]:
        """Submit in order and continue console delivery if journal forwarding fails.

        A failed merge stops submission. Retrying the whole list can count earlier cells twice.
        """
        for cell in cells:
            if cell.is_journal:
                self._forward_journal(cell)
            if cell.is_warning:
                self._warnings.append(cell)
            elif cell.is_journal:
                self._write([cell])
            else:
                self._buffer(cell)
        return Ok(None)

    def _forward_journal(self, cell: LogicCell) -> None:
        if self._journal_failed:
            return
        errors = self.journal_processor.process(cell.to_journal_record()).err()
        if errors is None:
            return

        self._journal_failed = True
        message = "External journal forwarding stopped for this run."
        if errors:
            message += " " + r"\n".join(errors[0].format_message().splitlines())
        self._warnings.append(WarningCell(message=message))

    def _buffer(self, cell: LogicCell) -> None:
        key = cell.aggregation_key()
        if key is None:
            self._cells.append(cell)
            return

        group = (type(cell), key)
        index = self._aggregation_index.get(group)
        if index is None:
            self._aggregation_index[group] = len(self._cells)
            self._cells.append(cell)
            return

        merged = self._cells[index].merge(cell).unwrap()
        if type(merged) is not type(cell) or merged.aggregation_key() != key or merged.is_warning or merged.is_journal:
            raise InvalidMerge(details={"cell_type": type(cell).__name__})
        self._cells[index] = merged

    def flush(self) -> None:
        cells = [*self._cells, *self._warnings]
        self.discard()
        self._warnings.clear()
        self._write(cells)

    def discard(self) -> None:
        self._cells.clear()
        self._aggregation_index.clear()

    def _write(self, cells: list[LogicCell]) -> None:
        if not cells:
            return
        # Render the complete batch before writing so rendering failures cannot
        # expose partial output. A failed stream write is not retried.
        text = self._render(cells)
        stream = self._stream if self._stream is not None else sys.stdout
        stream.write(text)
        stream.flush()

    def _render(self, cells: list[LogicCell]) -> str:
        """Prepare complete batch text; subclasses may override without handling streams."""
        protocol = runtime_config.get().protocol
        tool_name = settings.static_config.get().tool_name
        sequence = [output_cell for cell in cells for output_cell in cell.render(protocol)]
        return b"".join(
            cell.render(RenderContext(index=index, total=len(sequence), tool_name=tool_name))
            for index, cell in enumerate(sequence)
        ).decode("utf-8")
