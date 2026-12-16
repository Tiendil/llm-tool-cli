"""Reusable fields for application-owned configuration schemas."""

from typing import Annotated, Literal, TypeAliasType, TypeVar, get_args, get_origin

import pydantic
from pydantic_core import core_schema

from llm_tool_cli.config import errors
from llm_tool_cli.paths import RelativeProjectPath, validate_relative_project_path

__all__ = ["ConfigVersion", "SessionDir", "validate_relative_project_path"]


def _unwrap_annotation(annotation: object) -> object:
    """Follow named aliases and annotations to the underlying field type."""
    if isinstance(annotation, TypeAliasType) and annotation is not ConfigVersion:
        return _unwrap_annotation(annotation.__value__)
    if get_origin(annotation) is Annotated:
        return _unwrap_annotation(get_args(annotation)[0])
    return annotation


def _has_version_field(config_class: type[pydantic.BaseModel]) -> bool:
    """Identify a shared root version field and reject an unbound declaration."""
    field = config_class.model_fields.get("version")
    if field is None:
        return False
    annotation = _unwrap_annotation(field.annotation)
    if annotation is not ConfigVersion and get_origin(annotation) is not ConfigVersion:
        return False
    arguments = get_args(annotation)
    if not arguments or isinstance(arguments[0], TypeVar):
        raise errors.InvalidVersionDeclaration()
    return True


def _declared_version(source: object) -> int | None:
    annotation = _unwrap_annotation(source)
    if isinstance(annotation, TypeVar):
        # Pydantic builds the generic BaseConfig before the application supplies a version.
        return None
    versions = get_args(annotation)
    if get_origin(annotation) is not Literal or len(versions) != 1 or type(versions[0]) is not int:
        raise errors.InvalidVersionDeclaration()
    return versions[0]


def _config_version_schema(source: object, handler: pydantic.GetCoreSchemaHandler) -> core_schema.CoreSchema:
    supported = _declared_version(source)

    def validate_version(value: object, info: pydantic.ValidationInfo[object]) -> int:
        if supported is None:
            raise errors.InvalidVersionDeclaration()
        standalone = info.field_name is not None
        if isinstance(value, bool) or not isinstance(value, int):
            raise errors._VersionError(
                f"Configuration version must be an integer; received {value!r}.",
                errors.InvalidVersionType,
                standalone=standalone,
            )
        if value != supported:
            raise errors._VersionError(
                f"Unsupported configuration version {value}; supported version: {supported}.",
                errors.UnsupportedVersion,
                standalone=standalone,
            )
        return value

    return core_schema.with_info_before_validator_function(validate_version, handler(source))


type ConfigVersion[Version: int] = Annotated[Version, pydantic.GetPydanticSchema(_config_version_schema)]


type SessionDir = RelativeProjectPath
