from llm_tool_cli.subprocesses import CommandOutput


class TestCommandOutput:
    def test_stderr_text__replaces_invalid_utf8_and_preserves_whitespace(self) -> None:
        output = CommandOutput(stdout=b"", stderr=" café ".encode("utf-8") + b"\xff\r\n", returncode=1)

        assert output.stderr_text == " café \ufffd\r\n"
