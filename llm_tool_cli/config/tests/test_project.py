import os
from pathlib import Path
from typing import Literal

import pydantic
import pytest
from pytest_mock import MockerFixture

from llm_tool_cli.config import errors, initialize_project, load_project_config, project_context
from llm_tool_cli.config.project import ProjectConfig, project_config
from llm_tool_cli.config.tests.fixtures import project_settings, project_static_settings, runtime_settings
from llm_tool_cli.core.entities import BaseEntity, ToolName
from llm_tool_cli.core.errors import ContextValueNotSet, EnvironmentErrors
from llm_tool_cli.core.result import Err, Ok, Result, UnwrapError
from llm_tool_cli.core.settings import ConfigFilename, StaticConfig, static_config
from llm_tool_cli.paths import PathInput, ProjectConfigPath
from llm_tool_cli.paths.errors import InvalidProjectPath
from llm_tool_cli.runtime import RuntimeConfig, runtime_config

__all__ = ["project_settings", "project_static_settings", "runtime_settings"]

pytestmark = pytest.mark.usefixtures("project_static_settings")


class ApplicationConfig(BaseEntity):
    version: Literal[1] = 1
    count: int = 0


class TestProjectConfig:
    def test_project_dir__derives_from_configuration_path(self) -> None:
        config = ProjectConfig(config_path=ProjectConfigPath(Path("/project/custom.toml")))

        assert config.project_dir == Path("/project")

    @pytest.mark.parametrize("path", ["~/config.toml", "relative.toml"])
    def test_validate_config_path__rejects_unresolved_inputs(self, path: str) -> None:
        with pytest.raises(pydantic.ValidationError):
            ProjectConfig(config_path=ProjectConfigPath(Path(path)))


class TestProjectContext:
    def test_discovers_on_entry_without_loading_or_validating(self, tmp_path: Path, mocker: MockerFixture) -> None:
        project = tmp_path / "project"
        nested = project / "nested"
        nested.mkdir(parents=True)
        (tmp_path / "tool.toml").touch()
        path = project / "tool.toml"
        previous = ProjectConfig(config_path=ProjectConfigPath(tmp_path / "outer.toml"))
        validator = mocker.Mock()
        with (
            static_config.scope(static_config.get().replace(config_validator=validator)),
            project_config.scope(previous),
        ):
            scope = project_context(cwd=PathInput(nested))
            assert project_config.get() == previous
            path.write_bytes(b"\xff")
            mocker.patch.object(Path, "open", side_effect=AssertionError("unexpected configuration read"))

            with scope as result:
                assert result.unwrap() is None
                assert project_config.get().config_path == path
                assert project_config.get().project_dir == project
                assert not runtime_config.is_set()
            assert project_config.get() == previous
        validator.assert_not_called()

    def test_uses_literal_static_filename(self, tmp_path: Path) -> None:
        path = tmp_path / " custom.toml "
        path.touch()
        settings = static_config.get().replace(config_filename=ConfigFilename(path.name))
        with static_config.scope(settings), project_context(cwd=PathInput(tmp_path)) as result:
            result.unwrap()
            assert project_config.get().config_path == path

    @pytest.mark.parametrize("explicit", [False, True])
    def test_resolves_directory_aliases_and_accepts_explicit_paths_without_a_default(
        self, tmp_path: Path, explicit: bool
    ) -> None:
        project = tmp_path / "project"
        project.mkdir()
        (project / "tool.toml").touch()
        alias = tmp_path / "alias"
        alias.symlink_to(project, target_is_directory=True)
        settings = StaticConfig(tool_name=ToolName("test")) if explicit else static_config.get()
        path = ProjectConfigPath(Path("alias/tool.toml")) if explicit else None
        cwd = PathInput(tmp_path if explicit else alias)

        with static_config.scope(settings), project_context(cwd=cwd, path=path) as result:
            assert result.unwrap() is None
            assert project_config.get().config_path == project / "tool.toml"
            assert project_config.get().project_dir == project
        assert not project_config.is_set()

    def test_requires_an_explicit_path_when_no_default_is_configured(self, tmp_path: Path) -> None:
        with (
            static_config.scope(StaticConfig(tool_name=ToolName("test"))),
            project_context(cwd=PathInput(tmp_path)) as result,
        ):
            problem = result.unwrap_err()[0]
            assert isinstance(problem, errors.NotFound)
            assert problem.path == tmp_path
            assert not project_config.is_set()

    @pytest.mark.parametrize("kind", ["missing", "directory", "dangling"])
    def test_explicit_non_file_does_not_fall_back(self, tmp_path: Path, kind: str) -> None:
        (tmp_path / "tool.toml").touch()
        path = ProjectConfigPath(Path("custom.toml"))
        if kind == "directory":
            (tmp_path / path).mkdir()
        elif kind == "dangling":
            (tmp_path / path).symlink_to(tmp_path / "missing")

        with project_context(cwd=PathInput(tmp_path), path=path) as result:
            problem = result.unwrap_err()[0]
            assert isinstance(problem, errors.NotFound)
            assert problem.path == tmp_path / path
            assert not project_config.is_set()

    def test_missing_discovered_configuration(self, mocker: MockerFixture, tmp_path: Path) -> None:
        mocker.patch("llm_tool_cli.config.files.find_config", return_value=Ok(None))
        with project_context(cwd=PathInput(tmp_path)) as result:
            error = result.unwrap_err()[0]
            assert isinstance(error, errors.NotFound)
            assert error.path == tmp_path
            assert "tool.toml" in error.reason
            assert not project_config.is_set()

    def test_selection_failure_is_preserved(self, mocker: MockerFixture, tmp_path: Path) -> None:
        failures: EnvironmentErrors = [
            errors.DiscoveryFailed(path=tmp_path, reason="denied"),
            errors.NotFound(path=tmp_path, reason="missing"),
        ]
        mocker.patch("llm_tool_cli.config.project.locate_config", return_value=Err(failures.copy()))
        with project_context(cwd=PathInput(tmp_path)) as result:
            assert result.unwrap_err() == failures
            assert not project_config.is_set()

    @pytest.mark.parametrize("explicit", [False, True])
    def test_link_inspection_failure_preserves_cause_without_falling_back(
        self, tmp_path: Path, mocker: MockerFixture, explicit: bool
    ) -> None:
        project = tmp_path / "project"
        project.mkdir()
        (tmp_path / "tool.toml").touch()
        target = tmp_path / "target.toml"
        target.touch()
        link = ProjectConfigPath(project / ("custom.toml" if explicit else "tool.toml"))
        link.symlink_to(target)
        cause = PermissionError("inspection denied")
        original_stat = Path.stat

        def stat(path: Path, *, follow_symlinks: bool = True) -> os.stat_result:
            if path == link and follow_symlinks:
                raise cause
            return original_stat(path, follow_symlinks=follow_symlinks)

        mocker.patch.object(Path, "stat", autospec=True, side_effect=stat)

        with project_context(cwd=PathInput(project), path=link if explicit else None) as result:
            problem = result.unwrap_err()[0]
            assert isinstance(problem, errors.DiscoveryFailed)
            assert problem.path == link
            assert problem.cause == cause
            assert problem.reason == str(cause)
            assert not project_config.is_set()

    @pytest.mark.parametrize("explicit", [False, True])
    def test_loads_linked_config_with_the_link_parent_as_project_root(self, tmp_path: Path, explicit: bool) -> None:
        target = tmp_path / "other.toml"
        target.write_text("count = 7", encoding="utf-8")
        project = tmp_path / "project"
        project.mkdir()
        link = project / "tool.toml"
        link.symlink_to(target)
        path = ProjectConfigPath(link) if explicit else None
        previous = ProjectConfig(config_path=ProjectConfigPath(target))

        with project_config.scope(previous):
            with project_context(cwd=PathInput(project), path=path) as result:
                result.unwrap()
                assert project_config.get().config_path == link
                assert project_config.get().project_dir == project
                assert load_project_config(ApplicationConfig).unwrap().count == 7
            assert project_config.get() == previous

    @pytest.mark.parametrize("failure", [RuntimeError("body failed"), UnwrapError(error=[])])
    def test_restores_previous_project_after_body_failure(
        self, tmp_path: Path, runtime_settings: RuntimeConfig, failure: Exception
    ) -> None:
        previous = ProjectConfig(config_path=ProjectConfigPath(tmp_path / "outer.toml"))
        path = tmp_path / "tool.toml"
        path.touch()
        with project_config.scope(previous):
            with pytest.raises(type(failure)) as caught:
                with project_context(cwd=PathInput(tmp_path)) as result:
                    result.unwrap()
                    assert project_config.get().config_path == path
                    assert runtime_config.get() == runtime_settings
                    raise failure
            assert caught.value == failure
            assert project_config.get() == previous
            assert runtime_config.get() == runtime_settings


class TestLoadProjectConfig:
    def test_requires_an_active_project(self) -> None:
        with pytest.raises(ContextValueNotSet) as caught:
            load_project_config(ApplicationConfig)
        assert caught.value.details == {"name": "project_config"}

    def test_uses_selected_path_even_if_cwd_and_files_change(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (tmp_path / "tool.toml").write_text("count = 0", encoding="utf-8")
        project = tmp_path / "project"
        nested = project / "child"
        nested.mkdir(parents=True)
        path = ProjectConfigPath(project / "tool.toml")
        path.write_text("count = 1", encoding="utf-8")

        with project_context(cwd=PathInput(nested)) as selected:
            selected.unwrap()
            assert project_config.get().config_path == path
            assert load_project_config(ApplicationConfig).unwrap().count == 1
            monkeypatch.chdir(nested)
            (nested / "tool.toml").write_text("count = 2", encoding="utf-8")
            path.write_text("count = 3", encoding="utf-8")
            assert load_project_config(ApplicationConfig).unwrap().count == 3

            path.unlink()
            problem = load_project_config(ApplicationConfig).unwrap_err()[0]
            assert isinstance(problem, errors.Unreadable)
            assert problem.path == path
            assert project_config.get().config_path == path
            assert not runtime_config.is_set()
        assert not project_config.is_set()


class TestInitializeProject:
    @pytest.mark.parametrize("explicit", [False, True])
    def test_creates_validates_and_scopes_without_discovery(
        self, mocker: MockerFixture, tmp_path: Path, explicit: bool
    ) -> None:
        package = tmp_path / "package"
        (package / "fixtures").mkdir(parents=True)
        text = "version = 1\ncount = 5\n"
        (package / "fixtures/starter.toml").write_text(text, encoding="utf-8")
        mocker.patch("llm_tool_cli.config.files.importlib.resources.files", return_value=package)
        (tmp_path / "tool.toml").write_text("count = 9", encoding="utf-8")
        child = tmp_path / "child"
        child.mkdir()
        path = ProjectConfigPath(Path("custom.toml")) if explicit else None
        created = child / ("custom.toml" if explicit else "tool.toml")

        scope = initialize_project(
            ApplicationConfig, package="test", template="starter.toml", cwd=PathInput(child), path=path
        )
        assert not created.exists()
        with scope as result:
            assert result.unwrap().count == 5
            assert created.read_text(encoding="utf-8") == text
            assert project_config.get().config_path == created
            assert project_config.get().project_dir == child
        assert not project_config.is_set()

    @pytest.mark.parametrize(
        "text, error_type", [("version =", errors.InvalidToml), ("version = 2", errors.ValidationFailed)]
    )
    def test_invalid_starter_remains_on_disk_without_binding(
        self, mocker: MockerFixture, tmp_path: Path, text: str, error_type: type[errors.EnvironmentError]
    ) -> None:
        package = tmp_path / "package"
        (package / "fixtures").mkdir(parents=True)
        (package / "fixtures/starter.toml").write_text(text, encoding="utf-8")
        mocker.patch("llm_tool_cli.config.files.importlib.resources.files", return_value=package)
        with initialize_project(
            ApplicationConfig, package="test", template="starter.toml", cwd=PathInput(tmp_path)
        ) as result:
            assert isinstance(result.unwrap_err()[0], error_type)
            assert (tmp_path / "tool.toml").read_text(encoding="utf-8") == text
            assert not project_config.is_set()

    def test_creation_failure_skips_loading_and_preserves_binding(self, mocker: MockerFixture, tmp_path: Path) -> None:
        failure = errors.Unwritable(path=tmp_path / "tool.toml", reason="denied")
        mocker.patch("llm_tool_cli.config.project.initialize_config", return_value=Err([failure]))
        loading = mocker.patch("llm_tool_cli.config.project.load_config")
        previous = ProjectConfig(config_path=ProjectConfigPath(tmp_path / "active.toml"))
        with project_config.scope(previous):
            with initialize_project(
                ApplicationConfig, package="test", template="starter.toml", cwd=PathInput(tmp_path)
            ) as result:
                assert result.unwrap_err() == [failure]
                assert project_config.get() == previous
            assert project_config.get() == previous
        loading.assert_not_called()

    def test_missing_static_filename_is_internal_misuse(self, tmp_path: Path) -> None:
        with static_config.scope(StaticConfig(tool_name=ToolName("test"))):
            with pytest.raises(errors.ConfigFilenameNotSet):
                with initialize_project(
                    ApplicationConfig, package="test", template="starter.toml", cwd=PathInput(tmp_path)
                ):
                    pytest.fail("Project setup must reject missing application metadata.")
        assert not list(tmp_path.iterdir())

    @pytest.mark.parametrize("accepted", [False, True])
    def test_runs_application_validator_once_before_binding(
        self, tmp_path: Path, mocker: MockerFixture, project_settings: ProjectConfig, accepted: bool
    ) -> None:
        text = 'count = "5"\n'
        (tmp_path / "fixtures").mkdir()
        (tmp_path / "fixtures/starter.toml").write_text(text, encoding="utf-8")
        mocker.patch("llm_tool_cli.config.files.importlib.resources.files", return_value=tmp_path)
        path = tmp_path / "tool.toml"
        failures: EnvironmentErrors = [
            errors.ValidationFailed(path=path, reason="out of range", scope=("count",)),
            InvalidProjectPath(path="@/../outside"),
        ]
        calls: list[ApplicationConfig] = []

        def validate(config: pydantic.BaseModel) -> Result[None]:
            assert isinstance(config, ApplicationConfig)
            assert project_config.get() == project_settings
            calls.append(config)
            return Ok(None) if accepted else Err(failures.copy())

        with static_config.scope(static_config.get().replace(config_validator=validate)):
            with initialize_project(
                ApplicationConfig, package="test", template="starter.toml", cwd=PathInput(tmp_path)
            ) as result:
                if accepted:
                    assert result.unwrap() == ApplicationConfig(count=5)
                    assert project_config.get().config_path == path
                else:
                    assert project_config.get() == project_settings
                    assert result.unwrap_err() == failures
            assert project_config.get() == project_settings
        assert calls == [ApplicationConfig(count=5)]
        assert path.read_text(encoding="utf-8") == text


class TestLoadValidatedConfig:
    @pytest.mark.parametrize("accepted", [False, True])
    def test_validates_once_with_the_active_project_and_no_default_filename(
        self, tmp_path: Path, project_settings: ProjectConfig, accepted: bool
    ) -> None:
        path = ProjectConfigPath(tmp_path / "custom.toml")
        path.write_text('count = "5"', encoding="utf-8")
        failures: EnvironmentErrors = [
            errors.ValidationFailed(path=path, reason="out of range", scope=("count",)),
            InvalidProjectPath(path="@/../outside"),
        ]
        calls: list[ApplicationConfig] = []

        def validate(config: pydantic.BaseModel) -> Result[None]:
            assert isinstance(config, ApplicationConfig)
            assert project_config.get().config_path == path
            calls.append(config)
            return Ok(None) if accepted else Err(failures.copy())

        settings = StaticConfig(tool_name=ToolName("test"), config_validator=validate)
        with static_config.scope(settings), project_context(cwd=PathInput(tmp_path), path=path) as selected:
            selected.unwrap()
            result = load_project_config(ApplicationConfig)
            if accepted:
                assert result.unwrap() == ApplicationConfig(count=5)
            else:
                assert result.unwrap_err() == failures
            assert project_config.get().config_path == path
        assert project_config.get() == project_settings
        assert calls == [ApplicationConfig(count=5)]

    def test_unexpected_validator_failure_propagates(self, project_settings: ProjectConfig) -> None:
        project_settings.config_path.touch()
        failure = RuntimeError("application validator defect")

        def validate(config: pydantic.BaseModel) -> Result[None]:
            raise failure

        with static_config.scope(static_config.get().replace(config_validator=validate)):
            with pytest.raises(RuntimeError) as caught:
                load_project_config(ApplicationConfig)
        assert caught.value == failure
        assert project_config.get() == project_settings

    @pytest.mark.parametrize(
        "content, error_type",
        [
            (b"count =", errors.InvalidToml),
            (b"\xff", errors.InvalidEncoding),
            (b"version = 2", errors.ValidationFailed),
        ],
    )
    def test_loading_failure_preserves_active_project_and_skips_validator(
        self,
        project_settings: ProjectConfig,
        mocker: MockerFixture,
        content: bytes,
        error_type: type[errors.EnvironmentError],
    ) -> None:
        project_settings.config_path.write_bytes(content)
        validator = mocker.Mock()
        with static_config.scope(static_config.get().replace(config_validator=validator)):
            problem = load_project_config(ApplicationConfig).unwrap_err()[0]
            assert isinstance(problem, error_type)
            assert project_config.get() == project_settings
        validator.assert_not_called()

    def test_unexpected_loading_failure_propagates(
        self, mocker: MockerFixture, project_settings: ProjectConfig
    ) -> None:
        failure = RuntimeError("unexpected schema defect")
        mocker.patch("llm_tool_cli.config.project.load_config", side_effect=failure)
        with pytest.raises(RuntimeError) as caught:
            load_project_config(ApplicationConfig)
        assert caught.value == failure
        assert project_config.get() == project_settings
