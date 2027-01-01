from llm_tool_cli.core.entities import BaseEntity


class CommandOutput(BaseEntity):
    """The exit status and unmodified output of a completed command."""

    returncode: int
    stdout: bytes
    stderr: bytes

    @property
    def stderr_text(self) -> str:
        """Decode diagnostics even when the command emitted invalid UTF-8."""
        return self.stderr.decode("utf-8", errors="replace")
