"""Public configuration failures.

Concrete ``code`` values are stable compatibility identifiers. Callers may inspect
the returned values without parsing messages. ``path`` identifies the
failed operation's filesystem input; ``reason`` contains the original reason.
The producing operation preserves any underlying low-level exception as ``cause``.
"""

from pathlib import Path
from typing import ClassVar, Self

import pydantic

from llm_tool_cli.core import errors as core_errors
from llm_tool_cli.core import settings
from llm_tool_cli.core.entities import ExitCode


class InternalError(core_errors.InternalError):
    """Misuse of configuration setup interfaces."""


class ConfigFilenameNotSet(InternalError):
    message_template = "Project initialization requires a configuration filename in static settings."


class InvalidVersionDeclaration(InternalError):
    message_template = (
        "Declare exactly one integer version, for example BaseConfig[Literal[2]] or ConfigVersion[Literal[2]]."
    )


class EnvironmentError(core_errors.EnvironmentError):
    """Classification and filesystem context for configuration failures."""

    cli_exit_code: ClassVar[ExitCode] = ExitCode.configuration_error
    path: Path
    reason: str
    message: str = "{error.path}: {error.reason}"


class PathResolutionFailed(EnvironmentError):
    """An explicit path could not be resolved."""

    code: str = "config_path_resolution_failed"


class DiscoveryFailed(EnvironmentError):
    """The search directory or a candidate could not be inspected."""

    code: str = "config_discovery_failed"


class NotFound(EnvironmentError):
    """The explicit path or upward search did not identify a configuration file."""

    code: str = "config_not_found"


class Unreadable(EnvironmentError):
    """A configuration file could not be opened or read."""

    code: str = "config_unreadable"


class InvalidEncoding(EnvironmentError):
    """A configuration file does not contain valid UTF-8."""

    code: str = "config_invalid_encoding"


class InvalidToml(EnvironmentError):
    """A configuration file does not contain valid TOML."""

    code: str = "config_invalid_toml"


class ValidationFailed(EnvironmentError):
    """Parsed configuration does not satisfy the supplied model."""

    code: str = "config_validation_failed"


def _migration_command() -> str:
    if settings.static_config.is_set():
        return f"`{settings.static_config.get().tool_name} skill migrations`"
    return "the tool's `skill migrations` command"


class MissingVersion(ValidationFailed):
    """The configuration may predate explicit versioning."""

    ways_to_fix: list[str] = pydantic.Field(
        default_factory=lambda: [
            f"Run {_migration_command()} to identify the file format before adding `version` or migrating."
        ]
    )


class InvalidVersionType(ValidationFailed):
    ways_to_fix: list[str] = ["Set `version` to the unquoted integer that matches the file's format."]


class UnsupportedVersion(ValidationFailed):
    ways_to_fix: list[str] = pydantic.Field(
        default_factory=lambda: [
            f"If the configuration version is older, run {_migration_command()} for migration steps.",
            "If the configuration version is newer, upgrade the tool.",
        ]
    )


class ConfigValidationError(core_errors.DiagnosticValueError[Path, ValidationFailed]):
    """Raise a subclass in a Pydantic validator to customize a single configuration failure.

    Implement ``make_error(path, cause)`` to return a validation diagnostic.
    The loader attaches the original exception as its private cause.
    With multiple failures the loader preserves the full schema diagnostic
    and skips individual factories.
    """


class _VersionError(ConfigValidationError):
    def __init__(self, message: str, diagnostic: type[ValidationFailed], *, standalone: bool = False) -> None:
        super().__init__(message)
        self.diagnostic = diagnostic
        # BaseConfig validates at the root. A standalone field reports its own location.
        self.location = ("version",) if standalone else ()

    def __reduce__(self) -> tuple[type[Self], tuple[str, type[ValidationFailed]], dict[str, object]]:  # noqa: TAE002
        """Supply the diagnostic when copying because exception args contain only the message."""
        return type(self), (self.args[0], self.diagnostic), self.__dict__

    def make_error(self, path: Path, cause: pydantic.ValidationError) -> ValidationFailed:
        (detail,) = cause.errors()
        diagnostic = self.diagnostic if detail["loc"] == self.location else ValidationFailed
        return diagnostic(path=path, reason=str(cause))


class AlreadyExists(EnvironmentError):
    """The starter target already exists and was left untouched."""

    code: str = "config_already_exists"


class TemplateUnreadable(EnvironmentError):
    """A packaged starter could not be read as UTF-8 for the target path."""

    code: str = "config_template_unreadable"
    message: str = "could not read configuration template `{error.template}`: {error.reason}"
    template: str


class Unwritable(EnvironmentError):
    """Starter text could not be encoded or written to the target."""

    code: str = "config_unwritable"
