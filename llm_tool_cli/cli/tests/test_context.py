import io
import json
from pathlib import Path
from typing import Literal

import pytest
import typer
from pytest_mock import MockerFixture
from typer.core import TyperCommand
from typer.testing import CliRunner

from llm_tool_cli.cli.application import create_app
from llm_tool_cli.cli.context import CommandContext, command_context, command_prefix
from llm_tool_cli.cli.errors import InvalidArguments
from llm_tool_cli.config import BaseConfig
from llm_tool_cli.config import errors as config_errors
from llm_tool_cli.config import load_project_config, project_context
from llm_tool_cli.config.project import ProjectConfig, project_config
from llm_tool_cli.config.tests.fixtures import runtime_settings
from llm_tool_cli.core.entities import ExitCode, ToolName
from llm_tool_cli.core.errors import EnvironmentErrors
from llm_tool_cli.core.result import Err, UnwrapError
from llm_tool_cli.core.settings import ConfigFilename, initialize
from llm_tool_cli.core.tests.fixtures import isolated_settings
from llm_tool_cli.output import StreamOutputEmitter
from llm_tool_cli.output import output as active_output
from llm_tool_cli.output.tests.helpers import CollectingEmitter
from llm_tool_cli.paths import CacheRootPath, PathInput, ProjectConfigPath
from llm_tool_cli.protocol import Protocol
from llm_tool_cli.protocol.cell_shortcuts import info, operation_succeeded
from llm_tool_cli.protocol.logic_cells.base import LogicCell
from llm_tool_cli.protocol.logic_cells.warning import WarningCell
from llm_tool_cli.protocol.tests.helpers import assert_error_cells
from llm_tool_cli.runtime import RuntimeConfig, runtime_config
from llm_tool_cli.tool_cache import ToolCache

__all__ = ["isolated_settings", "runtime_settings"]


@pytest.mark.usefixtures("isolated_settings")
class TestCommandPrefix:
    def test_projectless_with_and_without_override(self, runtime_settings: RuntimeConfig) -> None:
        initialize(name=ToolName("demo"))
        expected = ["demo", "-p", "human"]

        assert command_prefix() == expected
        with runtime_config.scope(runtime_settings.replace(cache_dir_overridden=True)):
            assert command_prefix() == [*expected, "--cache-dir", str(runtime_settings.cache.root)]

    def test_active_project_keeps_paths_as_literal_arguments_in_order(self, tmp_path: Path) -> None:
        initialize(name=ToolName("example"))
        config = ProjectConfigPath(tmp_path / "my project's.toml")
        cache = CacheRootPath(tmp_path / "$shared cache")
        runtime = RuntimeConfig(protocol=Protocol.llm, cache=ToolCache(root=cache))
        expected = ["example", "-p", "llm", "--config", str(config)]

        with project_config.scope(ProjectConfig(config_path=config)), runtime_config.scope(runtime):
            assert command_prefix() == expected
            with runtime_config.scope(runtime.replace(cache_dir_overridden=True)):
                assert command_prefix() == [*expected, "--cache-dir", str(cache)]


@pytest.mark.usefixtures("isolated_settings")
class TestMigrationCommand:
    @pytest.mark.parametrize("protocol", list(Protocol))
    @pytest.mark.parametrize(
        ("text", "expect_command"),
        [
            ("", True),
            ("version = 1", True),
            ("version = 3", True),
            ("version = true", False),
            ("version = 2\nextra = 1", False),
        ],
    )
    def test_command_scope_renders_only_applicable_migration_guidance(
        self, tmp_path: Path, protocol: Protocol, text: str, expect_command: bool
    ) -> None:
        initialize(name=ToolName("sample-tool"))
        path = tmp_path / "tool.toml"
        path.write_text(text, encoding="utf-8")
        app = create_app(help="Inspect a test project.")

        @app.command()
        def show(context: typer.Context) -> None:
            with command_context(context) as command:
                context.with_resource(project_context(cwd=PathInput(Path.cwd()), path=command.config_input)).unwrap()
                load_project_config(BaseConfig[Literal[2]]).unwrap()

        result = CliRunner().invoke(app, ["-p", protocol.value, "--config", str(path), "show"])

        assert result.exit_code == ExitCode.configuration_error
        assert not result.stderr
        assert not project_config.is_set()
        if protocol == Protocol.automation:
            record = json.loads(result.stdout)
            assert "skill migrations" not in record["reason"]
            content = record["content"]
        else:
            content = result.stdout
        if expect_command:
            assert content.count("sample-tool skill migrations") == 1
            if text:
                assert "upgrade" in content
        else:
            assert "skill migrations" not in content


@pytest.mark.usefixtures("isolated_settings")
class TestCommandContext:
    def test_command_scope_without_project_flushes_and_restores_output(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        initialize(name=ToolName("test"))
        previous = CollectingEmitter()
        with active_output.scope(previous):
            with typer.Context(TyperCommand("show")) as context:
                context.params["config_path"] = ProjectConfigPath(Path("missing.toml"))
                with command_context(context):
                    assert not project_config.is_set()
                    active_output.get().emit([info("Without a project")]).unwrap()
                    assert not capsys.readouterr().out
                assert "Without a project" in capsys.readouterr().out
            assert active_output.get() == previous
        assert not previous.cells
        assert not active_output.is_set()
        assert not runtime_config.is_set()

    @pytest.mark.parametrize(
        "failure, exit_code, record_types",
        [
            (None, 0, ["operation_succeeded", "warning"]),
            (UnwrapError(error=[InvalidArguments(reason="Invalid input")]), 1, ["error", "warning"]),
            (RuntimeError("Unexpected failure"), 1, []),
            (typer.Exit(7), 7, []),
        ],
    )
    def test_command_scope_finalizes_using_active_emitter_before_framework_cleanup(
        self, tmp_path: Path, failure: Exception | None, exit_code: int, record_types: list[str]
    ) -> None:
        initialize(name=ToolName("test"))
        project = ProjectConfig(config_path=ProjectConfigPath(tmp_path / "active.toml"))
        project.config_path.write_bytes(b"\xff")
        cache = CacheRootPath(tmp_path / "active-cache")
        stream = io.StringIO()
        rendered: list[list[LogicCell]] = []

        class ProjectEmitter(StreamOutputEmitter):
            def _render(self, cells: list[LogicCell]) -> str:
                assert project_config.get() == project
                assert runtime_config.get().protocol == Protocol.automation
                assert runtime_config.get().cache.root == cache
                rendered.append(cells)
                return super()._render(cells)

        app = create_app(help="Exercise command finalization.")

        @app.command()
        def show(context: typer.Context) -> None:
            with command_context(context) as command:
                context.with_resource(project_context(cwd=PathInput(Path.cwd()), path=command.config_input)).unwrap()
                assert project_config.get() == project
                context.with_resource(runtime_config.scope(runtime_config.get().replace(cache=ToolCache(root=cache))))
                context.with_resource(active_output.scope(ProjectEmitter(stream=stream)))
                active_output.get().emit([WarningCell(message="A warning")]).unwrap()
                active_output.get().emit([operation_succeeded("Completed")]).unwrap()
                assert not stream.getvalue()
                if failure is not None:
                    raise failure

        previous_output = CollectingEmitter()
        previous_runtime = RuntimeConfig(
            protocol=Protocol.llm, cache=ToolCache(root=CacheRootPath(tmp_path / "outer-cache"))
        )
        previous_project = ProjectConfig(config_path=ProjectConfigPath(tmp_path / "outer.toml"))
        with (
            active_output.scope(previous_output),
            runtime_config.scope(previous_runtime),
            project_config.scope(previous_project),
        ):
            result = CliRunner().invoke(app, ["-p", "automation", "--config", str(project.config_path), "show"])
            assert active_output.get() == previous_output
            assert runtime_config.get() == previous_runtime
            assert project_config.get() == previous_project

        assert result.exit_code == exit_code, result.exception
        assert not result.stdout
        assert not result.stderr
        assert [json.loads(line)["type"] for line in stream.getvalue().splitlines()] == record_types
        assert bool(rendered) == bool(record_types)
        assert not previous_output.cells
        if failure is not None and not isinstance(failure, (typer.Exit, UnwrapError)):
            assert result.exception == failure

    def test_failed_discovery_skips_operation_and_restores_caller_resources(self, tmp_path: Path) -> None:
        initialize(name=ToolName("test"), config_filename=ConfigFilename("tool.toml"))
        app = create_app(help="Inspect a test project.")

        @app.command()
        def show(context: typer.Context) -> None:
            with command_context(context) as command:
                context.with_resource(project_context(cwd=PathInput(Path.cwd()), path=command.config_input)).unwrap()
                pytest.fail("A failed discovery must stop the command")

        missing = tmp_path / "missing.toml"
        previous = ProjectConfig(config_path=ProjectConfigPath(tmp_path / "outer.toml"))
        runtime = RuntimeConfig(protocol=Protocol.llm, cache=ToolCache(root=CacheRootPath(tmp_path / "outer-cache")))
        emitter = CollectingEmitter()
        emitter.emit([info("Outer output")]).unwrap()
        with project_config.scope(previous), runtime_config.scope(runtime), active_output.scope(emitter):
            result = CliRunner().invoke(app, ["-p", "automation", "--config", str(missing), "show"])
            assert project_config.get() == previous
            assert runtime_config.get() == runtime
            assert active_output.get() == emitter
            assert len(emitter.cells) == 1

        assert result.exit_code == ExitCode.configuration_error, result.output
        record = json.loads(result.stdout)
        assert_error_cells([record], [config_errors.NotFound(path=missing, reason=record["reason"])])

    def test_init__nested_skill_uses_leaf_command_default(self) -> None:
        initialize(name=ToolName("test"))
        with typer.Context(TyperCommand("root")) as root:
            with typer.Context(TyperCommand("group"), parent=root) as group:
                with typer.Context(TyperCommand("skill"), parent=group, info_name="skill") as context:
                    assert CommandContext(context).protocol == Protocol.llm

    @pytest.mark.parametrize(
        ("name", "expected"),
        [("skill", Protocol.llm), ("version", Protocol.human), ("alias", Protocol.human), (None, Protocol.human)],
    )
    def test_init__selects_default_for_invoked_name(self, name: str | None, expected: Protocol) -> None:
        initialize(name=ToolName("test"))
        with typer.Context(TyperCommand("different-name"), info_name=name) as context:
            command = CommandContext(context)
            assert command.protocol == expected
            assert command.config_input is None
            assert not project_config.is_set()
            assert context.meta == {}
        assert not runtime_config.is_set()

    @pytest.mark.parametrize("protocol", list(Protocol))
    def test_init__uses_root_inputs_for_nested_command(self, protocol: Protocol) -> None:
        initialize(name=ToolName("test"))
        with typer.Context(TyperCommand("root")) as root:
            root.params.update(protocol=protocol, config_path=ProjectConfigPath(Path("~/missing.toml")))
            with typer.Context(TyperCommand("group"), parent=root) as group:
                with typer.Context(TyperCommand("skill"), parent=group, info_name="skill") as child:
                    command = CommandContext(child)
                    assert command.protocol == protocol
                    assert command.config_input == Path("~/missing.toml")
                    assert not project_config.is_set()
        assert not runtime_config.is_set()

    def test_protocol__reads_current_runtime_instead_of_retaining_a_copy(self) -> None:
        initialize(name=ToolName("test"))
        with typer.Context(TyperCommand("show"), info_name="show") as context:
            context.params["protocol"] = Protocol.automation
            command = CommandContext(context)
            observed = [command.protocol]
            with runtime_config.scope(runtime_config.get().replace(protocol=Protocol.llm)):
                observed.append(command.protocol)
            observed.append(command.protocol)
            assert observed == [Protocol.automation, Protocol.llm, Protocol.automation]

    @pytest.mark.parametrize("cache_input", [None, "relative-cache", "~/home-cache", "/absolute-cache"])
    def test_init__exposes_cache_path_without_creating_storage(
        self, tmp_path: Path, mocker: MockerFixture, cache_input: str | None
    ) -> None:
        initialize(name=ToolName("test"))
        mocker.patch.dict("os.environ", {"HOME": str(tmp_path)})
        mocker.patch("llm_tool_cli.cli.context.Path.cwd", return_value=tmp_path)
        discovery = mocker.patch("llm_tool_cli.tool_cache.paths.user_cache_path", return_value=tmp_path / "default")
        expected = {
            None: tmp_path / "default",
            "relative-cache": tmp_path / "relative-cache",
            "~/home-cache": tmp_path / "home-cache",
            "/absolute-cache": Path("/absolute-cache"),
        }[cache_input]
        with typer.Context(TyperCommand("root")) as root:
            root.params["cache_dir"] = cache_input
            with typer.Context(TyperCommand("version"), parent=root) as context:
                with command_context(context):
                    assert runtime_config.get().cache.root == expected
                    assert not project_config.is_set()
        assert discovery.call_count == (1 if cache_input is None else 0)
        assert not list(tmp_path.iterdir())
        assert not runtime_config.is_set()

    def test_init__cache_selection_failure_preserves_caller_resources(
        self, tmp_path: Path, mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
    ) -> None:
        initialize(name=ToolName("test"))
        failures: EnvironmentErrors = [InvalidArguments(reason="first"), InvalidArguments(reason="second")]
        mocker.patch("llm_tool_cli.cli.context.resolve_cache_root", return_value=Err(failures))
        previous = RuntimeConfig(protocol=Protocol.llm, cache=ToolCache(root=CacheRootPath(tmp_path / "outer")))
        emitter = CollectingEmitter()
        emitter.emit([info("pending outer output")]).unwrap()
        with runtime_config.scope(previous), active_output.scope(emitter):
            with typer.Context(TyperCommand("show")) as context:
                context.params["protocol"] = Protocol.automation
                with pytest.raises(typer.Exit) as caught:
                    with command_context(context):
                        pytest.fail("Command must not run after failed cache selection")
                assert caught.value.exit_code == 1
                assert runtime_config.get() == previous
                assert active_output.get() == emitter
                assert len(emitter.cells) == 1
        records = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
        assert [record["reason"] for record in records] == ["first", "second"]
        assert not runtime_config.is_set()
        assert not active_output.is_set()

    @pytest.mark.parametrize("protocol", list(Protocol))
    @pytest.mark.parametrize("custom_stream", [False, True])
    def test_init__binds_output_with_selected_protocol_and_supports_stream_override(
        self, capsys: pytest.CaptureFixture[str], protocol: Protocol, custom_stream: bool
    ) -> None:
        initialize(name=ToolName("test"))
        messages = ["Café", "日本語"]
        stream = io.StringIO()

        with typer.Context(TyperCommand("show"), info_name="show") as context:
            context.params["protocol"] = protocol
            CommandContext(context)
            if custom_stream:
                context.with_resource(active_output.scope(StreamOutputEmitter(stream=stream)))
            active_output.get().emit([info(message) for message in messages]).unwrap()
            assert capsys.readouterr() == ("", "")
            assert not stream.getvalue()
            active_output.get().flush()

        captured = capsys.readouterr()
        output = stream.getvalue() if custom_stream else captured.out
        assert not (captured.out if custom_stream else stream.getvalue())
        assert not captured.err
        if protocol == Protocol.automation:
            records = [json.loads(line) for line in output.splitlines()]
            assert [record["content"] for record in records] == messages
        elif protocol == Protocol.human:
            assert output == "Café\n\n日本語\n\n"
        else:
            assert output.startswith("--TEST-CELL ")
            assert output.index(messages[0]) < output.index(messages[1])
