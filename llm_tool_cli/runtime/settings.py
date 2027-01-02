"""Effective runtime settings, independent of their input source."""

import pydantic

from llm_tool_cli.core.context import ContextValue
from llm_tool_cli.core.entities import BaseEntity
from llm_tool_cli.protocol import Protocol
from llm_tool_cli.tool_cache import ToolCache


class RuntimeConfig(BaseEntity):
    """Complete settings for an execution, including commands without a project."""

    protocol: Protocol
    cache: pydantic.InstanceOf[ToolCache]
    cache_dir_overridden: bool = False


runtime_config = ContextValue[RuntimeConfig]("runtime_config")
