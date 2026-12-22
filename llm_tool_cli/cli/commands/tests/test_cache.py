import json
from pathlib import Path

import pytest
import typer
from pytest_mock import MockerFixture
from typer.testing import CliRunner

from llm_tool_cli.cli.commands.tests.make import cache_app
from llm_tool_cli.cli.errors import InvalidArguments
from llm_tool_cli.config import errors as config_errors
from llm_tool_cli.config.project import project_config
from llm_tool_cli.config.runtime import runtime_config
from llm_tool_cli.core.context import ContextValue
from llm_tool_cli.core.entities import ToolName
from llm_tool_cli.core.errors import EnvironmentErrors
from llm_tool_cli.core.result import Err, Ok, Result
from llm_tool_cli.core.settings import ConfigFilename, initialize
from llm_tool_cli.core.tests.fixtures import isolated_settings
from llm_tool_cli.output import StreamOutputEmitter, output
from llm_tool_cli.paths import ProjectRootPath
from llm_tool_cli.protocol.tests.helpers import assert_error_cells, cell_payloads
from llm_tool_cli.tool_cache import ToolCache, errors
from llm_tool_cli.tool_cache.tests.helpers import cached_entry
from llm_tool_cli.tool_cache.tests.make import cache_storage

__all__ = ["isolated_settings"]


@pytest.mark.usefixtures("isolated_settings")
class TestRegisterCacheCleanCommand:
    @pytest.fixture(autouse=True)
    def initialize_settings(self, isolated_settings: None) -> None:
        initialize(name=ToolName("test"), config_filename=ConfigFilename("tool.toml"))

    @pytest.mark.parametrize(
        ("group_name", "scope"),
        [(None, "project"), ("objects", "project"), ("objects", "global"), ("objects", "all")],
    )
    @pytest.mark.parametrize("protocol", [None, "human", "llm", "automation"])
    def test_cleans_on_supplied_app_and_reports_repeated_invocations(  # noqa: CCR001 — Protocol and outcome cases.
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        group_name: str | None,
        protocol: str | None,
        scope: str,
    ) -> None:
        monkeypatch.chdir(tmp_path)
        root = tmp_path / "cache"
        project = ProjectRootPath(tmp_path / "project")
        project.mkdir()
        config: Path = project / "custom.toml"
        config.write_text("malformed[")
        entries = {
            "global": cached_entry(root),
            "project": cached_entry(root, project_root=project),
            "orphan": cached_entry(root, project_root=ProjectRootPath(tmp_path / "missing")),
        }

        def factory(context: typer.Context) -> Result[ToolCache]:
            if scope == "project":
                assert project_config.get().config_path == config
                assert project_config.get().project_dir == project
            else:
                assert not project_config.is_set()
            return Ok(cache_storage(runtime_config.get().cache_dir))

        app = cache_app(factory, group_name=group_name)
        options = [] if protocol is None else ["-p", protocol]
        selected = config if scope == "project" else tmp_path / "absent.toml"
        command = ["clean"] if group_name is None else [group_name, "clean"]
        flags = [] if scope == "project" else [f"--{scope}"]
        preserved: set[str] = set() if scope == "all" else set(entries) - {scope}
        arguments = [*options, "--cache-dir", str(root), "--config", str(selected), *command, *flags]

        for outcome in ("cleaned", "unchanged"):
            result = CliRunner().invoke(app, arguments)
            assert result.exit_code == 0, result.output
            assert not result.stderr
            if protocol == "automation":
                assert cell_payloads([json.loads(result.stdout)]) == [
                    {
                        "type": "cache",
                        "operation": "clean",
                        "cache_dir": str(root),
                        "scope": scope,
                        "outcome": outcome,
                        "content": None,
                    }
                ]
            else:
                assert outcome in result.stdout
                assert str(root) in result.stdout
                if protocol == "llm":
                    assert "--TEST-CELL " in result.stdout
                    assert f"scope={scope}" in result.stdout.splitlines()
                else:
                    assert f"scope: {scope}" in result.stdout.splitlines()
            assert {name for name, entry in entries.items() if entry.exists()} == preserved
            assert (root / "cache.lock").is_file()
            assert config.read_text() == "malformed["
            assert not project_config.is_set()
            assert not runtime_config.is_set()
            assert not output.is_set()

    @pytest.mark.parametrize("explicit", [False, True])
    def test_selects_nearest_project_unless_an_explicit_config_overrides_it(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, explicit: bool
    ) -> None:
        root = tmp_path / "cache"
        outer = ProjectRootPath(tmp_path / "outer")
        inner = ProjectRootPath(outer / "inner")
        nested = inner / "nested"
        nested.mkdir(parents=True)
        monkeypatch.chdir(nested)
        (outer / "tool.toml").write_text("malformed[")
        (inner / "tool.toml").write_text("malformed[")
        first = cached_entry(root, project_root=outer)
        second = cached_entry(root, project_root=inner)
        app = cache_app(lambda context: Ok(cache_storage(root)))
        options = ["--config", "../../tool.toml"] if explicit else []

        result = CliRunner().invoke(app, [*options, "objects", "clean"])

        assert result.exit_code == 0, result.output
        removed, preserved = (first, second) if explicit else (second, first)
        assert not removed.exists()
        assert (preserved / "payload" / "versions" / "first").read_bytes() == b"cached first revision"
        assert not project_config.is_set()

    @pytest.mark.parametrize("kind", ["undiscovered", "missing", "directory"])
    def test_missing_config_fails_before_selecting_cache_without_fallback(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
    ) -> None:
        monkeypatch.chdir(tmp_path)
        supplied = tmp_path / "custom.toml"
        options: list[str] = []
        if kind != "undiscovered":
            (tmp_path / "tool.toml").touch()
            options = ["--config", supplied.name]
        if kind == "directory":
            supplied.mkdir()

        def unexpected(context: typer.Context) -> Result[ToolCache]:
            raise AssertionError("Cache selection must wait for a project")

        root = tmp_path / "cache"
        result = CliRunner().invoke(
            cache_app(unexpected), ["-p", "automation", "--cache-dir", str(root), *options, "objects", "clean"]
        )

        assert result.exit_code == 2, result.output
        record = json.loads(result.stdout)
        expected = tmp_path if kind == "undiscovered" else supplied
        assert_error_cells([record], [config_errors.NotFound(path=expected, reason=record["reason"])])
        assert not root.exists()
        assert not runtime_config.is_set()
        assert not project_config.is_set()
        assert not output.is_set()

    def test_rejects_conflicting_flags_before_project_or_cache_selection(self, tmp_path: Path) -> None:
        def unexpected(context: typer.Context) -> Result[ToolCache]:
            raise AssertionError("Invalid scopes cannot select a cache")

        result = CliRunner().invoke(
            cache_app(unexpected),
            ["-p", "automation", "--config", str(tmp_path), "objects", "clean", "--all", "--global"],
        )

        assert result.exit_code == 1, result.output
        record = json.loads(result.stdout)
        assert_error_cells([record], [InvalidArguments(reason=record["reason"])])
        assert "--global" in record["reason"]
        assert "--all" in record["reason"]
        assert not runtime_config.is_set()
        assert not output.is_set()

    @pytest.mark.parametrize("flags", [[], ["--all"], ["--global"]])
    def test_absent_cache_stays_absent(self, tmp_path: Path, flags: list[str]) -> None:
        root = tmp_path / "missing"
        config = tmp_path / "custom.toml"
        config.touch()
        app = cache_app(lambda context: Ok(cache_storage(root)))
        result = CliRunner().invoke(app, ["-p", "automation", "--config", str(config), "objects", "clean", *flags])
        assert result.exit_code == 0, result.output
        assert json.loads(result.stdout)["outcome"] == "unchanged"
        assert not root.exists()

    @pytest.mark.parametrize(
        ("arguments", "exit_code"),
        [
            (["--help"], 0),
            (["objects"], 2),
            (["objects", "--help"], 0),
            (["objects", "clean", "--help"], 0),
            (["objects", "clean", "extra"], 2),
            (["objects", "clean", "--unknown"], 2),
            (["cache", "clean"], 2),
        ],
    )
    def test_registration_help_and_parsing_do_not_call_factory(self, arguments: list[str], exit_code: int) -> None:
        def unexpected(context: typer.Context) -> Result[ToolCache]:
            raise AssertionError("Cache selection is only for command execution.")

        app = cache_app(unexpected)
        result = CliRunner().invoke(app, arguments)
        assert result.exit_code == exit_code, result.output
        if arguments == ["objects", "clean", "--help"]:
            help_text = " ".join(result.stdout.split())
            assert "project" in help_text
            assert "default" in help_text
            assert "--global" in help_text
            assert "--all" in help_text

    @pytest.mark.parametrize("stage", ["factory", "clean"])
    @pytest.mark.parametrize("protocol", ["human", "llm", "automation"])
    def test_propagates_failures_without_success_and_restores_resources(
        self, tmp_path: Path, mocker: MockerFixture, stage: str, protocol: str
    ) -> None:
        binding = ContextValue[Path]("cache-test")
        cause = PermissionError("unreadable")
        problems: EnvironmentErrors = [
            errors.AccessFailed(path=tmp_path, reason="unreadable").with_cause(cause),
            errors.AccessFailed(path=tmp_path / "second", reason="also unreadable"),
        ]

        config = tmp_path / "custom.toml"
        config.touch()

        def factory(context: typer.Context) -> Result[ToolCache]:
            assert project_config.get().config_path == config
            context.with_resource(binding.scope(tmp_path))
            return Err(problems) if stage == "factory" else Ok(cache_storage(tmp_path))

        if stage == "clean":
            mocker.patch.object(ToolCache, "clean_project", return_value=Err(problems))

        original_flush = StreamOutputEmitter.flush

        def flush(emitter: StreamOutputEmitter) -> None:
            assert binding.get() == tmp_path
            assert project_config.get().config_path == config
            original_flush(emitter)

        mocker.patch.object(StreamOutputEmitter, "flush", flush)
        result = CliRunner().invoke(cache_app(factory), ["-p", protocol, "--config", str(config), "objects", "clean"])
        assert result.exit_code == 3
        assert not result.stderr
        if protocol == "automation":
            records = cell_payloads([json.loads(line) for line in result.stdout.splitlines()])
            assert len(records) == len(problems)
            for record, problem in zip(records, problems):
                expected = problem.as_record()
                content = record.pop("content")
                assert isinstance(content, str)
                assert content.startswith(str(expected.pop("message")))
                assert "Way" in content
                assert record == expected
        else:
            assert "unreadable" in result.stdout
            assert "unchanged" not in result.stdout
        assert problems[0].cause == cause
        assert not project_config.is_set()
        assert not binding.is_set()
        assert not runtime_config.is_set()
        assert not output.is_set()

    def test_unexpected_factory_failure_propagates_and_restores_resources(self, tmp_path: Path) -> None:
        binding = ContextValue[Path]("cache-test")

        def factory(context: typer.Context) -> Result[ToolCache]:
            context.with_resource(binding.scope(tmp_path))
            raise RuntimeError("factory failed")

        result = CliRunner().invoke(cache_app(factory), ["-p", "automation", "objects", "clean", "--global"])
        assert isinstance(result.exception, RuntimeError)
        assert not result.stdout
        assert not binding.is_set()
        assert not runtime_config.is_set()
        assert not output.is_set()
