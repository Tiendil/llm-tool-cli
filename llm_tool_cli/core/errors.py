from abc import ABC, abstractmethod
from collections.abc import Iterator, Mapping
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from typing import ClassVar, Self

import pydantic

from llm_tool_cli.core.entities import BaseEntity, ExitCode

_internal_error_scope_stack: ContextVar[tuple[str, ...]] = ContextVar("internal_error_scope", default=())
_environment_error_scope_stack: ContextVar[tuple[str, ...]] = ContextVar("environment_error_scope", default=())


@contextmanager
def error_scope(label: str, *, internal: bool = False, environment: bool = False) -> Iterator[None]:
    """Add diagnostic context for selected error categories in a block or synchronous function."""
    if not (internal or environment):
        raise ErrorScopeTargetRequired()
    label = label.strip()
    with ExitStack() as scopes:
        for enabled, variable in (
            (internal, _internal_error_scope_stack),
            (environment, _environment_error_scope_stack),
        ):
            if enabled and label:
                token = variable.set((*variable.get(), label))
                scopes.callback(variable.reset, token)
        yield


class InternalError(Exception):
    """Base for internal and technical exceptions with structured context.

    Details are copied shallowly and may contain arbitrary debugging context or
    technical propagation payloads. They are not environment-error diagnostics.
    """

    message_template: ClassVar[str | None] = None

    def __init__(
        self,
        message: str | None = None,
        *,
        details: Mapping[str, object] | None = None,
    ) -> None:
        self.details: dict[str, object] = dict(details) if details is not None else {}
        if message is None and self.message_template is not None:
            message = self.message_template.format(**self.details)
        super().__init__(type(self).__name__ if message is None else message)
        scope = _internal_error_scope_stack.get()
        if scope:
            self.add_note(f"Scope: {' > '.join(scope)}")

    @property
    def message(self) -> str:
        return super().__str__()


class ContextValueNotSet(InternalError):
    message_template = "Context value {name!r} is not set."


class ContextValueAlreadySet(InternalError):
    message_template = "Context value {name!r} is already set."


class ErrorScopeTargetRequired(InternalError):
    message_template = "An error scope must target internal errors, environment errors, or both."


class EnvironmentError(BaseEntity):
    """An expected operational failure returned as data.

    Subclasses declare typed context fields. Messages and corrective guidance may
    reference those fields using ``{error.field}``.
    """

    cli_exit_code: ClassVar[ExitCode] = ExitCode.environment_error
    code: str
    message: str
    ways_to_fix: list[str] = pydantic.Field(default_factory=list)
    scope: tuple[str, ...] = pydantic.Field(
        default_factory=_environment_error_scope_stack.get, exclude_if=lambda scope: not scope
    )
    _cause: Exception | None = pydantic.PrivateAttr(default=None)

    @property
    def cause(self) -> Exception | None:
        return self._cause

    def with_cause(self, cause: Exception) -> Self:
        """Attach the original failure at its translation boundary."""
        self._cause = cause
        return self

    def format_message(self) -> str:
        return self.message.format(error=self)

    def as_record(self) -> dict[str, object]:
        """Serialize typed context with the stable diagnostic record fields."""
        context = self.model_dump(mode="json", exclude={"code", "message", "ways_to_fix"})
        return {
            **context,
            "type": "error",
            "code": self.code,
            "message": self.format_message(),
        }


EnvironmentErrors = list[EnvironmentError]


class InvalidIdentifierFormat(EnvironmentError):
    """An input does not match the requested identifier type."""

    code: str = "invalid_identifier_format"
    message: str = "Invalid {error.id_type} {error.value!r}{error.missing_prefix}."
    ways_to_fix: list[str] = [
        "Start with {error.prefix_hint}an ASCII letter or underscore. "
        "After that, use only ASCII letters, digits or characters from `_{error.extra_chars}`."
    ]
    id_type: str
    value: str
    prefix: str = pydantic.Field(default="", exclude_if=lambda prefix: not prefix)
    extra_chars: str

    @property
    def missing_prefix(self) -> str:
        if self.value.startswith(self.prefix):
            return ""
        return f" (missing prefix {self.prefix!r})"

    @property
    def prefix_hint(self) -> str:
        return f"`{self.prefix}` followed by " if self.prefix else ""


class FieldValidationError(ValueError):
    """Raise in a Pydantic validator to pass a complete diagnostic to ``validate_model``."""

    def __init__(self, diagnostic: EnvironmentError) -> None:
        super().__init__(diagnostic)
        self.diagnostic = diagnostic

    def __str__(self) -> str:
        return self.diagnostic.format_message()


class DiagnosticValueError[Context, Diagnostic: EnvironmentError](ValueError, ABC):
    """A Pydantic validator failure that can build a diagnostic with context from its caller."""

    @abstractmethod
    def make_error(self, context: Context, cause: pydantic.ValidationError, /) -> Diagnostic:
        """Build the diagnostic from the caller's context and the original validation failure."""


def exit_code_for_errors(errors: EnvironmentErrors) -> ExitCode:
    """Return the highest declared exit code, or success for an empty list."""
    return max((error.cli_exit_code for error in errors), default=ExitCode.success)


class EnvironmentErrorsProxy(InternalError):
    """Carry environment errors through callbacks that cannot return results."""

    def __init__(self, errors: EnvironmentErrors) -> None:
        super().__init__(
            "This is a technical exception to pass an environment error up the call stack.",
            details={"errors": errors},
        )
