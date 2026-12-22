from abc import ABC, abstractmethod
from typing import Self, assert_never

import pydantic

from llm_tool_cli.core.entities import BaseEntity
from llm_tool_cli.core.result import Result
from llm_tool_cli.protocol.entities import AggregationKey, Protocol
from llm_tool_cli.protocol.errors import JournalConversionUnsupported, MergeUnsupported
from llm_tool_cli.protocol.journal import JournalRecord
from llm_tool_cli.protocol.output_cells.base import OutputCell


class LogicCell(BaseEntity, ABC):
    """Application data projected into prepared output cells for a protocol."""

    is_journal: bool = pydantic.Field(default=False, exclude=True)
    is_warning: bool = pydantic.Field(default=False, exclude=True)

    def aggregation_key(self) -> AggregationKey | None:
        """Return a stable key to merge pending ordinary cells of this type, or None to keep each one."""
        return None

    def merge(self, other: Self) -> Result[Self]:
        """Combine this pending cell with a later cell of the same type and key.

        Leave both inputs unchanged and preserve the type, key and delivery flags.
        Return Ok(self) to explicitly keep only the first occurrence.
        """
        raise MergeUnsupported(details={"cell_type": type(self).__name__})

    def to_journal_record(self) -> JournalRecord:
        """Journal-capable cells must describe their event explicitly."""
        raise JournalConversionUnsupported(details={"cell_type": type(self).__name__})

    def render(self, protocol: Protocol) -> list[OutputCell]:
        match protocol:
            case Protocol.human:
                return self.render_human()
            case Protocol.llm:
                return self.render_llm()
            case Protocol.automation:
                return self.render_automation()
            case _:
                assert_never(protocol)

    @abstractmethod
    def render_human(self) -> list[OutputCell]: ...  # noqa: E704

    @abstractmethod
    def render_llm(self) -> list[OutputCell]: ...  # noqa: E704

    @abstractmethod
    def render_automation(self) -> list[OutputCell]: ...  # noqa: E704
