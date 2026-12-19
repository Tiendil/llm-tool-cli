from typing import Annotated

import pydantic
import pytest

from llm_tool_cli.core.entities import BaseEntity
from llm_tool_cli.core.errors import EnvironmentError, FieldValidationError, error_scope
from llm_tool_cli.core.validation import validate_model


class InvalidQuantity(EnvironmentError):
    code: str = "invalid_quantity"
    message: str = "Invalid quantity {error.value}."
    ways_to_fix: list[str] = ["Use a positive quantity."]
    value: int


class InvalidInput(EnvironmentError):
    code: str = "invalid_input"
    message: str = "Invalid {error.field}. {error.reason}"
    ways_to_fix: list[str] = ["Check the input format."]
    field: str
    reason: str


def _fallback(field: str, reason: str) -> InvalidInput:
    return InvalidInput(field=field, reason=reason)


def _positive(value: int) -> int:
    if value <= 0:
        with error_scope("quantity", environment=True):
            raise FieldValidationError(InvalidQuantity(value=value))
    return value


class Batch(BaseEntity):
    quantities: list[Annotated[int, pydantic.AfterValidator(_positive)]]


class TestValidateModel:
    def test_returns_the_validated_model(self) -> None:
        result = validate_model(Batch, {"quantities": ["2"]}, root_field="batch", fallback=_fallback)

        assert result.unwrap() == Batch(quantities=[2])

    def test_preserves_mixed_diagnostics_in_input_order(self) -> None:
        with error_scope("request", environment=True):
            result = validate_model(Batch, {"quantities": [1, -2, "bad"]}, root_field="batch", fallback=_fallback)

        typed, ordinary = result.unwrap_err()
        assert isinstance(typed, InvalidQuantity)
        assert typed.value == -2
        assert typed.scope == ("request", "quantity", "quantities.1")
        assert isinstance(typed.cause, pydantic.ValidationError)
        first, second = typed.cause.errors()
        failure = first["ctx"]["error"]
        assert isinstance(failure, FieldValidationError)
        original = failure.diagnostic
        assert original.scope == ("request", "quantity")
        assert original.cause is None
        assert typed.ways_to_fix == original.ways_to_fix

        assert isinstance(ordinary, InvalidInput)
        assert ordinary.field == "quantities.2"
        assert ordinary.reason == second["msg"]
        assert ordinary.scope == ("request",)
        assert ordinary.cause == typed.cause

    @pytest.mark.parametrize(("data", "field"), [(None, "payload"), ({"quantities": [1], "": "extra"}, "")])
    def test_distinguishes_a_model_error_from_an_empty_field_name(self, data: object, field: str) -> None:
        result = validate_model(Batch, data, root_field="payload", fallback=_fallback)

        [error] = result.unwrap_err()
        assert isinstance(error, InvalidInput)
        assert error.field == field

    def test_uses_the_caller_field_for_a_typed_root_error(self) -> None:
        class Quantity(pydantic.RootModel[Annotated[int, pydantic.AfterValidator(_positive)]]):
            pass

        result = validate_model(Quantity, 0, root_field="amount", fallback=_fallback)

        [error] = result.unwrap_err()
        assert isinstance(error, InvalidQuantity)
        assert error.scope == ("quantity", "amount")

    def test_propagates_unexpected_validator_exceptions(self) -> None:
        class BrokenInput(BaseEntity):
            value: int

            @pydantic.field_validator("value")
            @classmethod
            def reject(cls, value: int) -> int:
                raise TypeError("validator defect")

        with pytest.raises(TypeError, match="validator defect"):
            validate_model(BrokenInput, {"value": 1}, root_field="input", fallback=_fallback)
