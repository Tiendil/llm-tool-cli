from pathlib import Path

from llm_tool_cli.paths import ProjectRootPath
from llm_tool_cli.tool_cache.tests.make import cache_storage


def cached_entry(root: Path, *, project_root: ProjectRootPath | None = None) -> Path:
    cache = cache_storage(root)
    access = cache.global_entry() if project_root is None else cache.project_entry(project_root)
    with access as result:
        entry = result.unwrap()
        payload = entry / "payload" / "versions"
        payload.mkdir(parents=True)
        (payload / "first").write_bytes(b"cached first revision")
        (payload / "second").write_bytes(b"cached second revision")
    return entry
