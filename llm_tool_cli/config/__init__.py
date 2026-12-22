"""Project scopes, configuration schemas, reusable fields, and file operations.

The exported names, ``config.fields``, and ``config.errors`` are public interfaces.
Applications supply a default filename for automatic discovery and initialization.
They own templates, schemas, workspace construction, and presentation of failures.
"""

from llm_tool_cli.config.entities import BaseConfig
from llm_tool_cli.config.files import (
    create_config,
    create_config_from_template,
    find_config,
    initialize_config,
    load_config,
    locate_config,
    read_toml,
    resolve_config_path,
    resolve_init_config_path,
)
from llm_tool_cli.config.project import initialize_project, load_project_config, project_context

__all__ = [
    "BaseConfig",
    "create_config",
    "create_config_from_template",
    "find_config",
    "initialize_config",
    "initialize_project",
    "load_config",
    "load_project_config",
    "locate_config",
    "project_context",
    "read_toml",
    "resolve_config_path",
    "resolve_init_config_path",
]
