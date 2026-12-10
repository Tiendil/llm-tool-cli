"""Application settings bound before command-line parsing in the active context."""

from pathlib import PurePath
from typing import Annotated, NewType

import pydantic

from llm_tool_cli.core.context import ContextValue
from llm_tool_cli.core.entities import BaseEntity, ToolName
from llm_tool_cli.core.errors import ContextValueAlreadySet

_ConfigFilename = NewType("_ConfigFilename", str)


def _validate_config_filename(value: str) -> "ConfigFilename":
    if value in ("", ".", "..") or PurePath(value).name != value:
        raise ValueError("A configuration filename must be a nonempty filename, not a path.")
    return ConfigFilename(value)


ConfigFilename = Annotated[
    _ConfigFilename,
    pydantic.StringConstraints(strict=True),
    pydantic.AfterValidator(_validate_config_filename),
]


class StaticConfig(BaseEntity):
    """Application identity available before command-line parsing."""

    tool_name: ToolName
    config_filename: ConfigFilename | None = None


static_config = ContextValue[StaticConfig]("static_config")


def initialize(*, name: ToolName, config_filename: ConfigFilename | None = None) -> None:
    value = StaticConfig(tool_name=name, config_filename=config_filename)
    if static_config.is_set():
        current = static_config.get()

        if current != value:
            raise ContextValueAlreadySet(details={"name": "static_config"})
        return

    static_config.initialize(value)
