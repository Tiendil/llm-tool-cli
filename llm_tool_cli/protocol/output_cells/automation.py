import pydantic

from llm_tool_cli.protocol import to_jsonl
from llm_tool_cli.protocol.output_cells.base import OutputCell, RenderContext


class AutomationOutputCell(OutputCell):
    """One JSON Lines record with optional structured fields."""

    record: dict[str, pydantic.JsonValue] = pydantic.Field(
        strict=True, default_factory=dict, exclude_if=lambda record: not record
    )

    def render(self, context: RenderContext) -> bytes:
        content = self.content.strip() if self.content else None
        return to_jsonl({"id": self.short_id, **self.meta, **self.record, "content": content}).encode("utf-8")
