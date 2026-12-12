"""Shared base model for application-owned configuration schemas."""

from __future__ import annotations

from collections.abc import Mapping

import pydantic

from llm_tool_cli.config.fields import ConfigVersion
from llm_tool_cli.core.entities import BaseEntity


class BaseConfig[Version: int](BaseEntity):
    """Base class for configuration schemas with a required version."""

    version: ConfigVersion[Version]

    @pydantic.model_validator(mode="before")
    @classmethod
    def _validate_version_first(cls, value: object, info: pydantic.ValidationInfo[object]) -> object:
        if not isinstance(value, Mapping):
            return value
        if "version" not in value:
            raise ValueError("Configuration version is required.")

        version_field = cls.model_fields["version"]
        adapter = pydantic.TypeAdapter(version_field.rebuild_annotation())
        adapter.validate_python(value["version"], context=info.context)
        return value
