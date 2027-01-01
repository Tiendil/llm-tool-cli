from llm_tool_cli.protocol.output_cells.base import OutputCell, RenderContext


class JournalTextOutputCell(OutputCell):
    """Compact journal presentation that preserves the original content."""

    def render(self, context: RenderContext) -> bytes:
        text = (self.content or "").replace("\\", "\\\\").replace("\r", "\\r").replace("\n", "\\n")
        return (text + "\n").encode("utf-8")
