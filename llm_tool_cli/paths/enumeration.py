"""Deterministic project-file discovery without symlink traversal."""

import os.path
import stat
from collections.abc import Iterator
from pathlib import Path

from llm_tool_cli.core.result import Err, Ok, Result, unwrap_to_error
from llm_tool_cli.paths.errors import FilesUnreadable, InvalidProjectPath
from llm_tool_cli.paths.filesystem import (
    ProjectRootPath,
    ResolvedProjectPath,
    _project_path_input,
    project_path_id_from_resolved,
    resolve_project_root,
)
from llm_tool_cli.paths.globs import ProjectGlobPattern, _compile_parts, _GlobPart
from llm_tool_cli.paths.normalization import ProjectPathId


@unwrap_to_error
def _project_glob(pattern: str, root: ProjectRootPath, supplied_root: Path) -> Result[ProjectGlobPattern]:
    """Interpret the pattern relative to the selected root without inspecting entries."""
    candidate = _project_path_input(pattern, root).unwrap()
    normalized = Path(os.path.normpath(candidate))
    input_path = Path(pattern)
    if input_path.is_absolute() or (input_path.parts and input_path.parts[0].startswith("~")):
        root_spelling = supplied_root.absolute()
        if normalized.is_relative_to(root_spelling):
            normalized = root / normalized.relative_to(root_spelling)
    if not normalized.is_relative_to(root):
        return Err([InvalidProjectPath(path=str(candidate))])
    relative = normalized.relative_to(root)
    text = ProjectPathId("@/" + "/".join(relative.parts))
    return ProjectGlobPattern._from_normalized(text, input_text=pattern)


def _glob_files(path: Path, parts: tuple[_GlobPart, ...], *, explicit: bool = True) -> Iterator[Path]:  # noqa: CCR001
    """Walk matching paths and reject links in the literal prefix."""
    try:
        mode = path.lstat().st_mode
    except (FileNotFoundError, NotADirectoryError):
        return

    if explicit and stat.S_ISLNK(mode):
        Err([InvalidProjectPath(path=str(path))]).unwrap()
    if not parts:
        if stat.S_ISREG(mode):
            yield path
        return
    if not stat.S_ISDIR(mode):
        return

    segment, *remaining = parts
    if segment.recursive:
        compiled = _compile_parts(parts, include_captures=False)
        for entry in _walk_files(path):
            if compiled.fullmatch(entry.relative_to(path).as_posix()):
                yield entry
        return
    compiled = _compile_parts((segment,), include_captures=False)
    explicit = explicit and segment.literal
    for entry in sorted(path.iterdir()):
        if compiled.fullmatch(entry.name):
            yield from _glob_files(entry, tuple(remaining), explicit=explicit)


def _walk_files(path: Path) -> Iterator[Path]:
    """Walk regular files without following links, including broken links."""
    try:
        mode = path.lstat().st_mode
    except (FileNotFoundError, NotADirectoryError):
        return
    if stat.S_ISREG(mode):
        yield path
    elif stat.S_ISDIR(mode):
        for entry in sorted(path.iterdir()):
            yield from _walk_files(entry)


@unwrap_to_error
def enumerate_files(root: Path, pattern: str = "**/*") -> Result[list[ProjectPathId]]:
    """Find regular files under the project root using a glob.

    Interpret root-anchored, root-relative, absolute, and home-relative inputs.
    Normalize the pattern lexically before inspecting search paths.
    Include hidden entries, skip all discovered symlinks, and reject symlinks
    in the literal prefix. Return unique ids in path-component order.
    """
    project_root = resolve_project_root(root).unwrap()
    normalized = _project_glob(pattern, project_root, root).unwrap()
    try:
        paths = sorted(set(_glob_files(project_root, normalized._parts)))
    except OSError as error:
        return Err([FilesUnreadable(path=str(project_root), reason=str(error)).with_cause(error)])
    return Ok([project_path_id_from_resolved(ResolvedProjectPath(path), project_root) for path in paths])
