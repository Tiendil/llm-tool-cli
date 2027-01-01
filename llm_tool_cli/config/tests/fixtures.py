"""Scoped application, runtime, and project settings for consumer tests."""

from collections.abc import Iterator
from pathlib import Path

import pytest

from llm_tool_cli.config.project import ProjectConfig, project_config
from llm_tool_cli.core.entities import ToolName
from llm_tool_cli.core.settings import ConfigFilename, StaticConfig, static_config
from llm_tool_cli.paths import CacheRootPath, ProjectConfigPath
from llm_tool_cli.protocol import Protocol
from llm_tool_cli.runtime import RuntimeConfig, runtime_config
from llm_tool_cli.tool_cache import ToolCache


@pytest.fixture
def project_static_settings() -> Iterator[StaticConfig]:
    value = StaticConfig(tool_name=ToolName("test"), config_filename=ConfigFilename("tool.toml"))
    with static_config.scope(value):
        yield value


@pytest.fixture
def runtime_settings(tmp_path: Path) -> Iterator[RuntimeConfig]:
    value = RuntimeConfig(protocol=Protocol.human, cache=ToolCache(root=CacheRootPath(tmp_path / "cache")))
    with runtime_config.scope(value):
        yield value


@pytest.fixture
def project_settings(tmp_path: Path) -> Iterator[ProjectConfig]:
    """Bind a project rooted at the test directory without filesystem loading."""
    value = ProjectConfig(config_path=ProjectConfigPath(tmp_path / "config.toml"))
    with project_config.scope(value):
        yield value
