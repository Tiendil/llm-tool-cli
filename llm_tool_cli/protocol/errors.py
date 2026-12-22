"""Internal failures in output cell construction, aggregation and formatting."""

from typing import ClassVar

from llm_tool_cli.core import errors as core_errors


class InternalError(core_errors.InternalError):
    """Base for internal output protocol failures."""


class ContentWithoutMediaType(InternalError):
    message_template: ClassVar[str] = "Cannot set content when media_type is None."


class UnsupportedFormatterMode(InternalError):
    message_template: ClassVar[str] = "Formatter for mode '{mode}' is not implemented."


class JournalConversionUnsupported(InternalError):
    message_template: ClassVar[str] = "Cell '{cell_type}' does not support journal conversion."


class MergeUnsupported(InternalError):
    message_template: ClassVar[str] = "Cell '{cell_type}' does not implement merge()."


class InvalidMerge(InternalError):
    message_template: ClassVar[str] = (
        "Merging '{cell_type}' must preserve the concrete cell type, aggregation key and delivery flags."
    )
