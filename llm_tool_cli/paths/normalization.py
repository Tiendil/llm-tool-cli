"""Lexical operations on project-path identifiers."""

from typing import Annotated, NewType

import pydantic

from llm_tool_cli.core.result import Err, Ok, Result
from llm_tool_cli.paths.errors import InvalidProjectPath

_ProjectPathId = NewType("_ProjectPathId", str)


def _validate_project_path_id(value: str) -> "ProjectPathId":
    if not is_project_path_id(value):
        raise ValueError("A project path identifier must be canonical.")
    return ProjectPathId(value)


ProjectPathId = Annotated[
    _ProjectPathId,
    pydantic.StringConstraints(strict=True),
    pydantic.AfterValidator(_validate_project_path_id),
]

_PROJECT_ROOT_PREFIX = "@/"


def normalize_project_path_id(value: str) -> Result[ProjectPathId]:
    """Normalize a root-anchored identifier without accessing the filesystem.

    Collapse redundant separators, remove ``.``, and resolve ``..`` lexically,
    representing the root as ``@/``.
    Reject missing ``@/``, trailing separators except for the root identifier,
    and traversal above the root with ``Err([InvalidProjectPath(...)])``.
    Preserve all other segment text.
    """
    if not value.startswith(_PROJECT_ROOT_PREFIX):
        return Err([InvalidProjectPath(path=value)])
    if value == _PROJECT_ROOT_PREFIX:
        return Ok(ProjectPathId(value))
    if value.endswith("/"):
        return Err([InvalidProjectPath(path=value)])

    parts: list[str] = []
    for part in value.removeprefix(_PROJECT_ROOT_PREFIX).split("/"):
        match part:
            case "" | ".":
                continue
            case "..":
                if not parts:
                    return Err([InvalidProjectPath(path=value)])
                parts.pop()
            case _:
                parts.append(part)

    return Ok(ProjectPathId(_PROJECT_ROOT_PREFIX + "/".join(parts)))


def is_project_path_id(value: object) -> bool:
    """Check whether an input is already a canonical project-path identifier.

    Return false for non-strings and values requiring lexical normalization.
    Do not access the filesystem or apply application-specific rules.
    """
    return isinstance(value, str) and normalize_project_path_id(value).ok() == value


def project_path_parts(value: ProjectPathId) -> tuple[str, ...]:
    """Return the components of an already canonical project-path identifier.

    The caller must establish canonical form before calling. Preserve segment
    text without filesystem access or repeated normalization and validation.
    """
    return tuple(value.removeprefix(_PROJECT_ROOT_PREFIX).split("/")) if value != _PROJECT_ROOT_PREFIX else ()


def join_path(root: ProjectPathId, relative: ProjectPathId) -> ProjectPathId:
    """Join canonical identifiers, treating '@/' as an empty relative path.

    For example, '@/docs' joined with '@/guide' becomes '@/docs/guide';
    joining '@/docs' with '@/' preserves '@/docs'. No normalization or I/O is needed.
    """
    suffix = relative.removeprefix("@/")
    return ProjectPathId(root.rstrip("/") + "/" + suffix) if suffix else root


def contains_path(root: ProjectPathId, path: ProjectPathId) -> bool:
    """Include a canonical root and its descendants, respecting segment boundaries.

    For example, '@/docs' includes '@/docs' and '@/docs/a', but not '@/docs-old'.
    '@/' includes every canonical identifier, including itself. This lexical
    relationship does not establish filesystem containment.
    """
    return root == "@/" or path == root or path.startswith(root + "/")
