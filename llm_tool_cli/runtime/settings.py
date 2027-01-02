"""Effective runtime settings, independent of their input source."""

import pydantic

from llm_tool_cli.core.context import ContextValue
from llm_tool_cli.core.entities import BaseEntity
from llm_tool_cli.paths import CacheRootPath
from llm_tool_cli.protocol import Protocol
from llm_tool_cli.tool_cache import ToolCache


class RuntimeConfig(BaseEntity):
    """Complete settings for an execution, including commands without a project."""

    protocol: Protocol
    cache: pydantic.InstanceOf[ToolCache]
    cache_dir_overridden: bool = False

    @property
    def cache_dir_override(self) -> CacheRootPath | None:
        """Return the resolved cache root only when the caller supplied --cache-dir."""
        return self.cache.root if self.cache_dir_overridden else None


runtime_config = ContextValue[RuntimeConfig]("runtime_config")
