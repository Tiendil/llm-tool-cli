import enum

import pydantic

from llm_tool_cli.core.entities import BaseEntity


class CacheCleanScope(enum.StrEnum):
    """Entries selected for cleanup in one cache root."""

    project = "project"
    global_ = "global"
    all = "all"


class CacheMarker(BaseEntity):
    """Identify an owned entry by its path relative to the selected cache root."""

    llm_tool_cli_cache: str = pydantic.Field(pattern=r"^(global|projects/[0-9a-f]{64})$")
