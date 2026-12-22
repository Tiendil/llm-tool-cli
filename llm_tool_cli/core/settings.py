"""Application settings bound before command-line parsing in the active context."""

from collections.abc import Callable
from pathlib import PurePath
from typing import Annotated, NewType

import pydantic
from pydantic.json_schema import SkipJsonSchema

from llm_tool_cli.core.context import ContextValue
from llm_tool_cli.core.entities import BaseEntity, ToolName
from llm_tool_cli.core.errors import ContextValueAlreadySet
from llm_tool_cli.core.result import Result

type ConfigValidator = Callable[[pydantic.BaseModel], Result[None]]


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
    """Application settings available before command-line parsing."""

    tool_name: ToolName
    config_filename: ConfigFilename | None = None
    config_validator: SkipJsonSchema[ConfigValidator | None] = pydantic.Field(default=None, exclude=True)


static_config = ContextValue[StaticConfig]("static_config")


def initialize(
    *,
    name: ToolName,
    config_filename: ConfigFilename | None = None,
    config_validator: ConfigValidator | None = None,
) -> None:
    """Set application identity and project configuration options before parsing commands.

    The optional validator runs after schema validation. Loading an existing
    project keeps it active during validation. Initialization validates the
    starter before binding its project. Validators that require a specific
    model should check its type before accessing application-specific fields.
    """
    value = StaticConfig(tool_name=name, config_filename=config_filename, config_validator=config_validator)
    if static_config.is_set():
        current = static_config.get()

        if current != value:
            raise ContextValueAlreadySet(details={"name": "static_config"})
        return

    static_config.initialize(value)
