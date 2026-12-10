"""Lexical identifiers, filesystem resolution, and project-root containment.

Lexical normalization is independent of the filesystem. Application-specific
syntax belongs to callers. ``paths.errors`` exposes public path failures.
"""

from llm_tool_cli.paths.entities import PathSegment
from llm_tool_cli.paths.enumeration import enumerate_files
from llm_tool_cli.paths.filesystem import (
    CacheRootPath,
    PathInput,
    ProjectConfigPath,
    ProjectRootPath,
    RelativeProjectPath,
    ResolvedProjectPath,
    normalize_path,
    project_path_id_from_filesystem,
    project_path_id_from_resolved,
    resolve_inside_project,
    resolve_project_path,
    resolve_project_root,
    resolve_root_anchored_path,
    validate_relative_project_path,
)
from llm_tool_cli.paths.globs import FileGlobPattern, glob_capture_names, match_glob
from llm_tool_cli.paths.normalization import (
    ProjectPathId,
    contains_path,
    is_project_path_id,
    join_path,
    normalize_project_path_id,
    project_path_parts,
)

__all__ = [
    "CacheRootPath",
    "FileGlobPattern",
    "PathInput",
    "PathSegment",
    "ProjectConfigPath",
    "ProjectPathId",
    "ProjectRootPath",
    "RelativeProjectPath",
    "ResolvedProjectPath",
    "contains_path",
    "enumerate_files",
    "glob_capture_names",
    "is_project_path_id",
    "join_path",
    "match_glob",
    "normalize_path",
    "normalize_project_path_id",
    "project_path_id_from_filesystem",
    "project_path_id_from_resolved",
    "project_path_parts",
    "resolve_inside_project",
    "resolve_project_path",
    "resolve_project_root",
    "resolve_root_anchored_path",
    "validate_relative_project_path",
]
