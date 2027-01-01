"""Project root selection and lexical paths below a root."""

import hashlib
import os
from pathlib import Path
from typing import Annotated, NewType

import pydantic

from llm_tool_cli.core.result import Err, Ok, Result, unwrap_to_error
from llm_tool_cli.paths.entities import PathSegment
from llm_tool_cli.paths.errors import InvalidProjectPath, PathResolutionFailed
from llm_tool_cli.paths.normalization import ProjectPathId, normalize_project_path_id, project_path_parts

PathInput = NewType("PathInput", Path)
CacheRootPath = NewType("CacheRootPath", Path)
ProjectConfigPath = NewType("ProjectConfigPath", Path)
ProjectRootPath = NewType("ProjectRootPath", Path)
ResolvedProjectPath = NewType("ResolvedProjectPath", Path)
_RelativeProjectPath = NewType("_RelativeProjectPath", Path)


def validate_relative_project_path(path: Path) -> "RelativeProjectPath":
    """Return a project-relative path or raise ValueError for absolute paths or parent references."""
    if path.is_absolute():
        raise ValueError("Project paths must be relative to the project root.")

    if any(part == ".." for part in path.parts):
        raise ValueError("Project paths must not contain parent-directory references.")

    return RelativeProjectPath(path)


RelativeProjectPath = Annotated[_RelativeProjectPath, pydantic.AfterValidator(validate_relative_project_path)]


def _filesystem_input(value: str) -> Result[PathInput]:
    if not value:
        return Err([InvalidProjectPath(path=value)])
    try:
        return Ok(PathInput(Path(value).expanduser()))
    except (OSError, RuntimeError) as error:
        return Err([PathResolutionFailed(path=value, reason=str(error)).with_cause(error)])


def _absolute_path(path: Path) -> Result[Path]:
    """Collapse parent segments without following symlinks."""
    try:
        return Ok(Path(os.path.abspath(path)))
    except OSError as error:
        return Err([PathResolutionFailed(path=str(path), reason=str(error)).with_cause(error)])


@unwrap_to_error
def resolve_project_path(value: str, root: Path, *, allow_absolute: bool = True) -> Result[ResolvedProjectPath]:
    """Build an absolute path under the supplied root, preserving symlink names.

    Relative filesystem inputs use the root. The absolute path restriction
    applies after home expansion and only to filesystem inputs.
    """
    project_root = ProjectRootPath(_absolute_path(root).unwrap())
    if value.startswith("@"):
        return resolve_root_anchored_path(value, project_root)
    path = _filesystem_input(value).unwrap()
    if path.is_absolute() and not allow_absolute:
        return Err([InvalidProjectPath(path=value)])
    return resolve_inside_project(project_root / path, project_root)


@unwrap_to_error
def normalize_path(value: str, root: Path, *, cwd: Path | None = None) -> Result[ProjectPathId]:
    """Normalize a project identifier or a filesystem path relative to cwd or the root.

    Absolute inputs and cwd must use the same spelling of the root.
    Links under the root keep their names even when they point outside it.
    """
    if value.startswith("@"):
        return normalize_project_path_id(value)
    project_root = ProjectRootPath(_absolute_path(root).unwrap())
    path = _filesystem_input(value).unwrap()
    candidate = (cwd if cwd is not None else project_root) / path
    resolved = resolve_inside_project(candidate, project_root).unwrap()
    return Ok(project_path_id_from_resolved(resolved, project_root))


@unwrap_to_error
def project_path_id_from_filesystem(path: Path, root: Path) -> Result[ProjectPathId]:
    """Convert a filesystem path to a project identifier without following links.

    Relative roots and paths use the process working directory. Do not expand
    home markers, interpret identifiers, or require an existing target.
    """
    project_root = ProjectRootPath(_absolute_path(root).unwrap())
    resolved = resolve_inside_project(path, project_root).unwrap()
    return Ok(project_path_id_from_resolved(resolved, project_root))


def project_path_id_from_resolved(path: ResolvedProjectPath, root: ProjectRootPath) -> ProjectPathId:
    """Convert a resolved path at or below its resolved root to an identifier.

    The path must already have passed containment resolution for this root.
    Preserve segment text without filesystem access or repeated validation.
    """
    return ProjectPathId("@/" + "/".join(path.relative_to(root).parts))


def resolve_project_root(root: Path) -> Result[ProjectRootPath]:
    """Resolve a filesystem root without requiring an existing directory.

    Relative roots use the process working directory. Resolve symlinks and
    parent segments without expanding home markers. Return filesystem
    resolution failures with their original cause.
    """
    try:
        # Non-strict resolution can silently leave a symlink loop unresolved.
        try:
            resolved = root.resolve(strict=True)
        except FileNotFoundError:
            if hasattr(os.path, "ALLOW_MISSING"):
                resolved = Path(os.path.realpath(root, strict=os.path.ALLOW_MISSING))
            else:
                resolved = root.resolve()
        return Ok(ProjectRootPath(resolved))
    except (OSError, RuntimeError) as error:
        return Err([PathResolutionFailed(path=str(root), reason=str(error)).with_cause(error)])


def path_hash(path: Path) -> PathSegment:
    """Hash a caller-resolved absolute path without accessing the filesystem."""
    normalized = os.path.normcase(str(path))
    return PathSegment(hashlib.sha256(os.fsencode(normalized)).hexdigest())


@unwrap_to_error
def resolve_inside_project(path: Path, root: ProjectRootPath) -> Result[ResolvedProjectPath]:
    """Require the normalized absolute path to be at or below the supplied root.

    Relative paths use the process working directory. A symlink under the
    root may point outside it. This check only concerns the path's spelling.
    """
    resolved = _absolute_path(path).unwrap()
    if not resolved.is_relative_to(root):
        return Err([InvalidProjectPath(path=str(path))])

    return Ok(ResolvedProjectPath(resolved))


@unwrap_to_error
def resolve_root_anchored_path(value: str, root: ProjectRootPath) -> Result[ResolvedProjectPath]:
    """Normalize an ``@/`` identifier and join it to the root without filesystem access."""
    normalized = normalize_project_path_id(value).unwrap()
    path = root.joinpath(*project_path_parts(normalized))
    return resolve_inside_project(path, root)
