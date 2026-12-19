"""Construct Pydantic models from external input and report validation failures."""

from collections.abc import Callable

import pydantic

from llm_tool_cli.core.errors import EnvironmentError, EnvironmentErrors, FieldValidationError
from llm_tool_cli.core.result import Err, Ok, Result


def validate_model[T: pydantic.BaseModel](
    model: type[T],
    data: object,
    *,
    root_field: str,
    fallback: Callable[[str, str], EnvironmentError],
) -> Result[T]:
    """Return the validated model or one diagnostic per failure in Pydantic order.

    For a ``FieldValidationError``, append the dotted field path to a copy of
    the diagnostic's captured scope. For other failures, call
    ``fallback(field, message)`` to construct a diagnostic. Both paths use
    ``root_field`` when Pydantic reports a failure on the model itself.
    Each returned diagnostic has the Pydantic validation exception as its
    private cause. Other exceptions propagate unchanged.
    """
    try:
        return Ok(model.model_validate(data))
    except pydantic.ValidationError as exc:
        errors: EnvironmentErrors = []
        for detail in exc.errors():
            location = detail["loc"] or (root_field,)
            field = ".".join(map(str, location))
            failure = detail.get("ctx", {}).get("error")
            error = (
                failure.diagnostic.replace(scope=(*failure.diagnostic.scope, field))
                if isinstance(failure, FieldValidationError)
                else fallback(field, detail["msg"])
            )
            errors.append(error.with_cause(exc))
        return Err(errors)
