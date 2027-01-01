import re
from enum import IntEnum
from typing import TYPE_CHECKING, ClassVar, Self

import pydantic
from pydantic_core import core_schema

if TYPE_CHECKING:
    from llm_tool_cli.core.result import Result


class ExitCode(IntEnum):
    success = 0
    invalid_arguments = 1
    configuration_error = 2
    environment_error = 3


class BaseEntity(pydantic.BaseModel):
    """Shared validation, copying, and JSON serialization for structured values."""

    model_config = pydantic.ConfigDict(
        str_strip_whitespace=False,
        allow_inf_nan=False,
        validate_default=True,
        extra="forbid",
        frozen=True,
        validate_assignment=True,
        from_attributes=False,
        ser_json_bytes="base64",
        val_json_bytes="base64",
    )

    def replace(self, **changes: object) -> Self:
        """Return a deep copy with trusted changes applied without validation."""
        return self.model_copy(update=changes, deep=True)

    def to_json(self) -> str:
        return self.model_dump_json(indent=2)

    @classmethod
    def from_json(cls, json_data: str) -> Self:
        return cls.model_validate_json(json_data)


class Slug(str):
    """A trimmed identifier of lowercase ASCII words separated by single hyphens."""

    __slots__ = ()

    def __new__(cls, value: str) -> Self:
        """Strip outer whitespace, then validate without rewriting the identifier."""
        value = value.strip()
        if re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", value) is None:
            raise ValueError("A slug must contain lowercase ASCII letters or digits separated by single hyphens.")
        return super().__new__(cls, value)

    @classmethod
    def __get_pydantic_core_schema__(
        cls, _source_type: object, handler: pydantic.GetCoreSchemaHandler
    ) -> core_schema.CoreSchema:
        return core_schema.no_info_after_validator_function(cls, handler(str))


class ToolName(Slug):
    """One canonical name shared by application identity, storage, and output."""

    __slots__ = ()


class Identifier(str):
    """A case-sensitive name starting with an ASCII letter or underscore.

    Subsequent characters may also be ASCII digits. Declare the rules in the
    subclass body, where they are compiled. Set `extra_chars = ".-"` to allow
    dots and hyphens after the first character.
    Set `prefix = "$"` to require a literal dollar sign before the name.
    The string retains the prefix and `.name` returns the name alone.

    Construction raises ValueError for invalid text. Use is_valid() for a
    boolean check or parse() for a Result with an InvalidIdentifierFormat error.
    """

    __slots__ = ()
    prefix: ClassVar[str] = ""
    extra_chars: ClassVar[str] = ""
    _pattern: ClassVar[re.Pattern[str] | None] = None

    def __init_subclass__(cls) -> None:
        super().__init_subclass__()
        cls._pattern = (
            re.compile(rf"{re.escape(cls.prefix)}[A-Za-z_][A-Za-z0-9_{re.escape(cls.extra_chars)}]*")
            if cls.prefix or cls.extra_chars
            else None
        )

    def __new__(cls, value: str) -> Self:
        # A subclass may allow characters that this type rejects.
        if type(value) is cls:
            return value
        if not cls.is_valid(value):
            from llm_tool_cli.core.errors import FieldValidationError, InvalidIdentifierFormat

            raise FieldValidationError(
                InvalidIdentifierFormat(
                    id_type=cls.__name__,
                    value=value if isinstance(value, str) else repr(value),
                    prefix=cls.prefix,
                    extra_chars=cls.extra_chars,
                )
            )
        return super().__new__(cls, str.__str__(value))

    @property
    def name(self) -> str:
        """Return the validated name without the declared prefix."""
        return self.removeprefix(self.prefix)

    @classmethod
    def is_valid(cls, value: object) -> bool:
        if not isinstance(value, str):
            return False
        if cls._pattern is None:
            return str.isascii(value) and str.isidentifier(value)
        return cls._pattern.fullmatch(value) is not None

    @classmethod
    def parse(cls, text: str) -> "Result[Self]":
        """Parse external input and report invalid syntax as InvalidIdentifierFormat."""
        # The result and error modules depend on BaseEntity.
        from llm_tool_cli.core import errors, result

        try:
            return result.Ok(cls(text))
        except errors.FieldValidationError as exc:
            return result.Err([exc.diagnostic])

    @classmethod
    def __get_pydantic_core_schema__(
        cls, _source_type: object, _handler: pydantic.GetCoreSchemaHandler
    ) -> core_schema.CoreSchema:
        return core_schema.no_info_plain_validator_function(
            cls,
            json_schema_input_schema=core_schema.str_schema(),
            serialization=core_schema.to_string_ser_schema(),
        )


class VariableName(Identifier):
    """A dollar-prefixed variable such as `$task_id`. Its `.name` is `task_id`."""

    __slots__ = ()
    prefix = "$"


class CheckedId(str):
    """A prefixed numeric ID with a Base62 suffix to catch typing mistakes.

    Set a nonempty `prefix` on each subclass. With prefix "job", JobId.build(42)
    produces "job-42-Q". JobId(text) raises ValueError for invalid IDs.
    Pydantic reads and writes strings and raises ValidationError for invalid IDs.
    """

    __slots__ = ()
    prefix: ClassVar[str] = ""

    def __new__(cls, value: str) -> Self:
        identifier = cls._parse(value)
        if identifier is None:
            raise ValueError(f"Invalid {cls.__name__}: {value!r}")
        return identifier

    @staticmethod
    def _encode_base62(number: int) -> str:
        alphabet = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
        digits = []
        while number > 0:
            number, index = divmod(number, len(alphabet))
            digits.append(alphabet[index])
        return "".join(reversed(digits)) or alphabet[0]

    @classmethod
    def build(cls, number: int) -> Self:
        """Build an ID from a nonnegative integer supplied by the caller."""
        if not cls.prefix:
            raise ValueError(f"{cls.__name__} requires a nonempty prefix.")
        if not isinstance(number, int) or isinstance(number, bool) or number < 0:
            raise ValueError("An ID number must be a nonnegative integer.")
        # Integer subclasses may format their values differently.
        number = int(number)
        return super().__new__(cls, f"{cls.prefix}-{number}-{cls._encode_base62(number)}")

    @classmethod
    def _parse(cls, value: object) -> Self | None:
        if not isinstance(value, str):
            return None
        try:
            _, number, _ = value.rsplit("-", 2)
            identifier = cls.build(int(number))
        except ValueError:
            return None
        return identifier if identifier == value else None

    @classmethod
    def is_valid(cls, value: object) -> bool:
        """Check the prefix, exact decimal spelling and suffix."""
        return cls._parse(value) is not None

    @property
    def number(self) -> int:
        return int(self.rsplit("-", 2)[1])

    @classmethod
    def __get_pydantic_core_schema__(
        cls, _source_type: object, _handler: pydantic.GetCoreSchemaHandler
    ) -> core_schema.CoreSchema:
        return core_schema.no_info_after_validator_function(cls, core_schema.str_schema(strict=True))
