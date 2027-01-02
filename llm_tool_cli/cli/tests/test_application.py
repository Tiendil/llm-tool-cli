from pathlib import Path

import pytest
import typer
from pytest_mock import MockerFixture
from typer.testing import CliRunner

from llm_tool_cli.cli.application import create_app
from llm_tool_cli.cli.context import CommandContext
from llm_tool_cli.config.project import project_config
from llm_tool_cli.core.entities import ToolName
from llm_tool_cli.core.settings import initialize
from llm_tool_cli.core.tests.fixtures import isolated_settings
from llm_tool_cli.paths import CacheRootPath
from llm_tool_cli.protocol import Protocol
from llm_tool_cli.runtime import RuntimeConfig, runtime_config
from llm_tool_cli.tool_cache import ToolCache

__all__ = ["isolated_settings"]


@pytest.fixture
def app() -> typer.Typer:
    application = create_app(help="Inspect test resources.")

    @application.command(help="Show a test resource.")
    def show() -> None:
        raise AssertionError("Help and completion must not execute the command.")

    return application


@pytest.mark.usefixtures("isolated_settings")
class TestCreateApp:
    @pytest.mark.parametrize("option", ["-p", "--protocol"])
    @pytest.mark.parametrize("protocol", list(Protocol))
    def test_nested_commands_and_repeated_invocations(
        self, tmp_path: Path, mocker: MockerFixture, option: str, protocol: Protocol
    ) -> None:
        initialize(name=ToolName("test"))
        mocker.patch.dict("os.environ", {"HOME": str(tmp_path)})
        default_cache = CacheRootPath(tmp_path / "default-cache")
        mocker.patch("llm_tool_cli.tool_cache.paths.user_cache_path", return_value=default_cache)
        application = create_app(help="Inspect nested resources.")
        group = typer.Typer()
        application.add_typer(group, name="nested")
        received: list[RuntimeConfig] = []
        cache_inputs: list[str | None] = []

        @group.command()
        def show(context: typer.Context) -> None:
            command = CommandContext(context)
            received.append(runtime_config.get())
            cache_inputs.append(context.find_root().params["cache_dir"])
            assert command.config_input == context.find_root().params["config_path"]
            assert context.obj == {"other": "state"}
            assert context.find_root().meta == {}

        runner = CliRunner()
        explicit = runner.invoke(
            application,
            [option, protocol.value, "--config", "~/custom.toml", "--cache-dir", "~/custom-cache", "nested", "show"],
            obj={"other": "state"},
        )
        assert not runtime_config.is_set()
        explicit_default = runner.invoke(
            application, ["--cache-dir", str(default_cache), "nested", "show"], obj={"other": "state"}
        )
        assert not runtime_config.is_set()
        unspecified = runner.invoke(application, ["nested", "show"], obj={"other": "state"})
        assert not runtime_config.is_set()

        for result in (explicit, explicit_default, unspecified):
            assert result.exit_code == 0, result.exception
            assert result.stdout == result.stderr == ""
        assert [(config.protocol, config.cache.root, config.cache_dir_overridden) for config in received] == [
            (protocol, tmp_path / "custom-cache", True),
            (Protocol.human, default_cache, True),
            (Protocol.human, default_cache, False),
        ]
        assert [config.cache_dir_override for config in received] == [
            tmp_path / "custom-cache",
            default_cache,
            None,
        ]
        assert cache_inputs == ["~/custom-cache", str(default_cache), None]

    @pytest.mark.parametrize(
        ("failure", "exit_code"),
        [(None, 0), (typer.Exit(7), 7), (RuntimeError("command failed"), 1)],
    )
    def test_restores_outer_runtime_after_command(
        self, tmp_path: Path, mocker: MockerFixture, failure: Exception | None, exit_code: int
    ) -> None:
        initialize(name=ToolName("test"))
        cache = CacheRootPath(tmp_path / "cache")
        mocker.patch("llm_tool_cli.tool_cache.paths.user_cache_path", return_value=cache)
        application = create_app(help="Inspect scoped options.")
        received: list[RuntimeConfig] = []

        @application.command()
        def show(context: typer.Context) -> None:
            command = CommandContext(context)
            received.append(runtime_config.get())
            assert command.protocol == Protocol.human
            if failure is not None:
                raise failure

        outer = RuntimeConfig(protocol=Protocol.automation, cache=ToolCache(root=CacheRootPath(tmp_path / "outer")))
        with runtime_config.scope(outer):
            result = CliRunner().invoke(application, ["show"])

            assert result.exit_code == exit_code
            assert [(config.protocol, config.cache.root) for config in received] == [(Protocol.human, cache)]
            assert runtime_config.get() == outer

        assert not runtime_config.is_set()
        if failure is not None and not isinstance(failure, typer.Exit):
            assert isinstance(result.exception, type(failure))
            assert result.exception.args == failure.args

    def test_subcommand_parse_error_leaves_runtime_unbound(self, app: typer.Typer) -> None:
        result = CliRunner().invoke(app, ["-p", "automation", "show", "--unknown"])

        assert result.exit_code == 2
        assert "No such option" in result.stderr
        assert not runtime_config.is_set()

    def test_invalid_protocol_stops_execution(self, app: typer.Typer, isolated_settings: None) -> None:
        initialize(name=ToolName("test"))

        result = CliRunner().invoke(app, ["--protocol", "invalid", "show"])

        assert result.exit_code == 1
        assert not result.stderr
        assert result.stdout.startswith("--TEST-CELL ")
        assert result.stdout.count(" BEGIN--\n") == 1
        assert "code=invalid_arguments\n" in result.stdout
        assert not runtime_config.is_set()
        assert not project_config.is_set()

    @pytest.mark.parametrize("option", ["-p", "--protocol", "--config", "--cache-dir"])
    def test_missing_option_value(self, app: typer.Typer, option: str) -> None:
        result = CliRunner().invoke(app, [option])

        assert result.exit_code == 2
        assert not result.stdout
        assert "requires an argument" in result.stderr

    @pytest.mark.parametrize("option", ["-h", "--help"])
    @pytest.mark.parametrize("command", [[], ["show"]])
    def test_help_aliases(self, app: typer.Typer, option: str, command: list[str]) -> None:
        result = CliRunner().invoke(app, [*command, option])

        assert result.exit_code == 0
        assert not result.stderr
        assert not runtime_config.is_set()
        assert ("Show a test resource." if command else "Inspect test resources.") in result.stdout
        assert "--help" in result.stdout
        assert "-h" in result.stdout
        if not command:
            assert "--protocol" in result.stdout
            assert "-p" in result.stdout
            assert "--config" in result.stdout
            assert "--cache-dir" in result.stdout
            assert "--show-completion" in result.stdout
            assert "--install-completion" in result.stdout

    def test_show_completion_does_not_install(self, app: typer.Typer, mocker: MockerFixture) -> None:
        mocker.patch("typer.completion._get_shell_name", return_value="bash")
        install = mocker.patch("typer.completion.install")

        result = CliRunner().invoke(app, ["--show-completion"], prog_name="sample")

        assert result.exit_code == 0
        assert not result.stderr
        assert "_SAMPLE_COMPLETE" in result.stdout
        assert "complete" in result.stdout
        install.assert_not_called()

    def test_install_completion_is_explicit(self, app: typer.Typer, mocker: MockerFixture) -> None:
        install = mocker.patch("typer.completion.install", return_value=("bash", "/test/completion.sh"))

        assert CliRunner().invoke(app, ["--help"]).exit_code == 0
        install.assert_not_called()

        result = CliRunner().invoke(app, ["--install-completion"])

        assert result.exit_code == 0
        assert not result.stderr
        install.assert_called_once_with()

    def test_applications_have_independent_commands(self, app: typer.Typer) -> None:
        other = create_app(help="Other resources.")

        result = CliRunner().invoke(other, ["show"])

        assert result.exit_code == 2
        assert "No such command" in result.stderr
