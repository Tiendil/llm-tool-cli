"""Project preparation and scoped settings, independent of CLI frameworks."""

from collections.abc import Iterator
from contextlib import contextmanager

import pydantic

from llm_tool_cli.config import errors
from llm_tool_cli.config.files import _is_config_file, initialize_config, load_config, locate_config
from llm_tool_cli.core import settings
from llm_tool_cli.core.context import ContextValue
from llm_tool_cli.core.entities import BaseEntity
from llm_tool_cli.core.result import Err, Ok, Result, unwrap_to_error
from llm_tool_cli.paths import PathInput, ProjectConfigPath, ProjectRootPath


class ProjectConfig(BaseEntity):
    config_path: ProjectConfigPath

    @pydantic.field_validator("config_path")
    @classmethod
    def validate_config_path(cls, value: ProjectConfigPath) -> ProjectConfigPath:
        if not value.is_absolute():
            raise ValueError("The active configuration path must be absolute.")
        return value

    @property
    def project_dir(self) -> ProjectRootPath:
        return ProjectRootPath(self.config_path.parent)


project_config = ContextValue[ProjectConfig]("project_config")


@contextmanager
def project_context(*, cwd: PathInput, path: ProjectConfigPath | None = None) -> Iterator[Result[None]]:
    """Bind the project identified by an existing configuration file without reading its contents."""
    selected = locate_config(settings.static_config.get().config_filename, path=path, cwd=cwd)
    if selected.is_err():
        yield Err(selected.unwrap_err())
        return
    config_path = selected.unwrap()
    # Upward discovery already checked the file. Explicit paths are only resolved.
    if path is not None:
        try:
            is_file = _is_config_file(config_path)
        except OSError as exc:
            yield Err([errors.DiscoveryFailed(path=config_path, reason=str(exc)).with_cause(exc)])
            return
        if not is_file:
            yield Err([errors.NotFound(path=config_path, reason="Expected an existing configuration file.")])
            return
    with project_config.scope(ProjectConfig(config_path=config_path)):
        yield Ok(None)


def load_project_config[T: pydantic.BaseModel](config_class: type[T]) -> Result[T]:
    """Read and validate the active project's configuration.

    A project must already be bound. Loading leaves the binding unchanged,
    including when schema or application validation fails.
    """
    return _load_validated_config(project_config.get().config_path, config_class)


@contextmanager
def initialize_project[T: pydantic.BaseModel](
    config_class: type[T],
    *,
    package: str,
    template: str,
    cwd: PathInput,
    path: ProjectConfigPath | None = None,
) -> Iterator[Result[T]]:
    """Create and validate a starter, binding its project for the scope.

    Creation never searches parent directories or overwrites an existing file.
    A created file remains on disk if subsequent validation fails.
    """
    filename = settings.static_config.get().config_filename
    if filename is None:
        raise errors.ConfigFilenameNotSet()
    selected = initialize_config(filename, package=package, template=template, cwd=cwd, path=path)
    if selected.is_err():
        yield Err(selected.unwrap_err())
        return
    config_path = selected.unwrap()
    loaded = _load_validated_config(config_path, config_class)
    if loaded.is_err():
        yield loaded
        return
    with project_config.scope(ProjectConfig(config_path=config_path)):
        yield loaded


@unwrap_to_error
def _load_validated_config[T: pydantic.BaseModel](path: ProjectConfigPath, config_class: type[T]) -> Result[T]:
    config = load_config(path, config_class).unwrap()
    validator = settings.static_config.get().config_validator
    if validator is not None:
        validator(config).unwrap()
    return Ok(config)
