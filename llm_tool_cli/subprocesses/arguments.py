"""Validate configured commands and resolve whole-argument variable references."""

from collections.abc import Mapping, Sequence
from typing import Annotated

import pydantic

from llm_tool_cli.core.entities import VariableName
from llm_tool_cli.core.errors import FieldValidationError
from llm_tool_cli.core.result import Err, Ok, Result
from llm_tool_cli.subprocesses.errors import InvalidCommandArgument


def _validate_command(value: object) -> object:
    if not isinstance(value, (list, tuple)) or not value:
        raise ValueError("a command must be a nonempty array of strings")
    if value[0] == "":
        raise ValueError("a command must start with a nonempty executable name or path")
    return value


def _validate_argument(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("a command argument must be a string")
    if "\0" in value:
        raise ValueError("a command argument cannot contain NUL")
    return value


def _variable_name(argument: str) -> str | None:
    if not argument.startswith(VariableName.prefix):
        return None
    try:
        return VariableName(argument).name
    except FieldValidationError as exc:
        raise ValueError(
            f"invalid variable reference {argument!r}, expected {VariableName.prefix!r} followed by "
            "an ASCII letter or underscore, then ASCII letters, digits or underscores"
        ) from exc


def _validate_reference(argument: str) -> str:
    _variable_name(argument)
    return argument


type _Command[Argument] = Annotated[tuple[Argument, ...], pydantic.BeforeValidator(_validate_command)]
_Argument = Annotated[str, pydantic.BeforeValidator(_validate_argument)]
CommandArguments = _Command[_Argument]
CommandTemplate = _Command[Annotated[_Argument, pydantic.AfterValidator(_validate_reference)]]


def resolve_arguments(arguments: Sequence[str], variables: Mapping[str, str]) -> Result[list[str]]:
    """Replace whole $name arguments once, looking up names only in variables.

    The sequence may omit the executable or be empty. Failure returns one
    InvalidCommandArgument with the zero-based index of the first invalid item.
    """
    resolved = []
    for index, argument in enumerate(arguments):
        try:
            name = _variable_name(_validate_argument(argument))
            if name is None:
                resolved.append(argument)
                continue
            if name not in variables:
                raise ValueError(f"unknown variable {argument}")
            resolved.append(_validate_argument(variables[name]))
        except ValueError as error:
            return Err([InvalidCommandArgument(index=index, reason=str(error))])
    return Ok(resolved)
