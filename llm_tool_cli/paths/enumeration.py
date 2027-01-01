"""Deterministic project-file discovery by logical path."""

import errno
import os
import stat
from collections.abc import Callable, Iterator
from pathlib import Path

from llm_tool_cli.core.result import Err, Ok, Result
from llm_tool_cli.paths.errors import FilesUnreadable
from llm_tool_cli.paths.filesystem import ProjectRootPath, ResolvedProjectPath, project_path_id_from_resolved
from llm_tool_cli.paths.globs import ProjectGlobPattern, _compile_parts, _GlobPart
from llm_tool_cli.paths.normalization import ProjectPathId


def _target(path: Path) -> os.stat_result | None:
    try:
        return path.stat()
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError as error:
        if error.errno == errno.ELOOP:
            return None
        raise


def _walk_files(  # noqa: CCR001
    directory: Path, ancestors: set[tuple[int, int]], cycles: list[Path]
) -> Iterator[Path]:
    """Prune cycles on this branch while allowing sibling aliases of the same directory."""
    for entry in directory.iterdir():
        target = _target(entry)
        if target is None:
            continue
        if stat.S_ISREG(target.st_mode):
            yield entry
        elif stat.S_ISDIR(target.st_mode):
            identity = (target.st_dev, target.st_ino)
            if identity in ancestors:
                cycles.append(entry)
                continue
            ancestors.add(identity)
            try:
                yield from _walk_files(entry, ancestors, cycles)
            finally:
                ancestors.remove(identity)


def _glob_files(path: Path, parts: tuple[_GlobPart, ...], cycles: list[Path]) -> Iterator[Path]:  # noqa: CCR001
    target = _target(path)
    if target is None:
        return
    if not parts:
        if stat.S_ISREG(target.st_mode):
            yield path
        return
    if not stat.S_ISDIR(target.st_mode):
        return

    segment = parts[0]
    if segment.recursive:
        compiled = _compile_parts(parts, include_captures=False)
        for entry in _walk_files(path, {(target.st_dev, target.st_ino)}, cycles):
            if compiled.fullmatch(entry.relative_to(path).as_posix()):
                yield entry
        return
    compiled = _compile_parts((segment,), include_captures=False)
    for entry in path.iterdir():
        if compiled.fullmatch(entry.name):
            yield from _glob_files(entry, parts[1:], cycles)


def enumerate_project_files(
    root: ProjectRootPath, pattern: ProjectGlobPattern, *, on_cycle: Callable[[ProjectPathId], None] | None = None
) -> Result[list[ProjectPathId]]:
    """Follow links and return unique names in path-component order.

    After successful enumeration, on_cycle receives each directory skipped
    because it would revisit an ancestor during recursive traversal.
    """
    cycles: list[Path] = []
    try:
        paths = sorted(set(_glob_files(root, pattern._parts, cycles)))
    except OSError as error:
        return Err([FilesUnreadable(path=str(root), reason=str(error)).with_cause(error)])
    if on_cycle is not None:
        for directory in sorted(cycles):
            on_cycle(project_path_id_from_resolved(ResolvedProjectPath(directory), root))
    return Ok([project_path_id_from_resolved(ResolvedProjectPath(path), root) for path in paths])
