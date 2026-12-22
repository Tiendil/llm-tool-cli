from collections.abc import Callable
from pathlib import Path
from typing import Annotated

import typer

from llm_tool_cli.cli.context import command_context
from llm_tool_cli.cli.errors import InvalidArguments
from llm_tool_cli.config import project_context
from llm_tool_cli.config.project import project_config
from llm_tool_cli.core.result import Err, Result
from llm_tool_cli.output import output
from llm_tool_cli.paths import PathInput
from llm_tool_cli.tool_cache import CacheCleanScope, ToolCache
from llm_tool_cli.tool_cache.cells import CacheCleanCell


def register_cache_clean_command(  # noqa: CCR001 — The nested callback checks two flags and selects a cleanup scope.
    app: typer.Typer,
    *,
    cache_factory: Callable[[typer.Context], Result[ToolCache]],
    help: str = (
        "Remove the current project's cache by default. "
        "Use the nearest configuration file or select one with --config PATH clean. "
        "Use --global for shared data only or --all for shared data and every project."
    ),
) -> None:
    """Register only ``clean`` on the supplied app; the caller owns any group.

    The factory runs after scope selection and may retain invocation
    resources through the supplied context. It owns cache selection and policy.
    Registration, help, and parsing never construct or access the cache.
    """

    @app.command("clean", help=help)
    def clean(
        context: typer.Context,
        global_cache: Annotated[bool, typer.Option("--global", help="Remove only the global cache.")] = False,
        all_caches: Annotated[
            bool, typer.Option("--all", help="Remove global data and all projects' caches.")
        ] = False,
    ) -> None:
        with command_context(context) as command:
            if global_cache and all_caches:
                Err([InvalidArguments(reason="--global and --all cannot be used together.")]).unwrap()

            if not (global_cache or all_caches):
                context.with_resource(project_context(cwd=PathInput(Path.cwd()), path=command.config_input)).unwrap()

            cache = cache_factory(context).unwrap()
            if all_caches:
                scope = CacheCleanScope.all
                result = cache.clean_all()
            elif global_cache:
                scope = CacheCleanScope.global_
                result = cache.clean_global()
            else:
                scope = CacheCleanScope.project
                result = cache.clean_project(project_config.get().project_dir)

            cell = CacheCleanCell(cache_dir=cache.root, scope=scope, changed=result.unwrap())
            output.get().emit([cell]).unwrap()
