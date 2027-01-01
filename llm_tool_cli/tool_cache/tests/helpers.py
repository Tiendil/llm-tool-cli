from contextlib import AbstractContextManager
from pathlib import Path

from llm_tool_cli.config.project import ProjectConfig, project_config
from llm_tool_cli.paths import ProjectConfigPath, ProjectRootPath
from llm_tool_cli.tool_cache.tests.make import cache_storage


def selected_project(root: ProjectRootPath) -> AbstractContextManager[None]:
    return project_config.scope(ProjectConfig(config_path=ProjectConfigPath(root / "tool.toml")))


def cached_entry(root: Path, *, project_root: ProjectRootPath | None = None) -> Path:
    cache = cache_storage(root)
    if project_root is None:
        entry = cache.global_entry().unwrap()
    else:
        with selected_project(project_root):
            entry = cache.project_entry().unwrap()
    payload = entry / "payload" / "versions"
    payload.mkdir(parents=True)
    (payload / "first").write_bytes(b"cached first revision")
    (payload / "second").write_bytes(b"cached second revision")
    return entry
