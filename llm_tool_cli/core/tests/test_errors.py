import asyncio
import json
from pathlib import Path
from types import MappingProxyType
from typing import ClassVar

import pytest

from llm_tool_cli.core.entities import ExitCode
from llm_tool_cli.core.errors import (
    EnvironmentError,
    EnvironmentErrors,
    EnvironmentErrorsProxy,
    ErrorScopeTargetRequired,
    FieldValidationError,
    InternalError,
    error_scope,
    exit_code_for_errors,
)


class BrokenState(InternalError):
    message_template: ClassVar[str] = "Broken {thing}"


class TestInternalError:
    @pytest.mark.parametrize("message", [None, "", "operation failed"])
    def test_init__message_fallback(self, message: str | None) -> None:
        error = InternalError(message)
        expected = "InternalError" if message is None else message

        assert error.message == expected
        assert str(error) == expected
        assert error.args == (expected,)

    def test_init__formats_template_from_details(self) -> None:
        details: dict[str, object] = {"thing": "state {literal}"}
        error = BrokenState(details=MappingProxyType(details))

        assert error.details == details
        assert error.message == "Broken state {literal}"
        assert str(error) == error.message
        assert error.args == (error.message,)

    @pytest.mark.parametrize("message", ["", "literal {thing}", "{"])
    def test_init__explicit_message_overrides_template(self, message: str) -> None:
        error = BrokenState(message)

        assert error.message == message
        assert str(error) == message
        assert error.args == (message,)

    @pytest.mark.parametrize("template", ["Invalid state", ""])
    def test_init__constant_template_without_details(self, template: str) -> None:
        class InvalidState(InternalError):
            message_template: ClassVar[str] = template

        error = InvalidState()

        assert error.message == template
        assert error.details == {}

    def test_init__missing_template_context_raises(self) -> None:
        with pytest.raises(KeyError, match="thing"):
            BrokenState()

    @pytest.mark.parametrize("details", [None, {}])
    def test_init__empty_details_are_independent(self, details: dict[str, object] | None) -> None:
        first = InternalError(details=details)
        second = InternalError(details=details)
        first.details["path"] = "config.toml"

        assert not second.details
        if details is not None:
            assert not details

    def test_init__copies_mapping(self) -> None:
        details: dict[str, object] = {"path": "original.toml"}
        error = InternalError(details=MappingProxyType(details))
        details["path"] = "changed.toml"
        details["extra"] = True

        assert error.details == {"path": "original.toml"}

    def test_init__nested_values_remain_shared(self) -> None:
        items = ["original"]
        error = InternalError(details={"items": items})
        items.append("added")

        assert error.details["items"] == ["original", "added"]

    def test_message__uses_exception_arguments(self) -> None:
        error = InternalError("original")
        error.args = ("updated",)

        assert error.message == str(error) == "updated"

    @pytest.mark.parametrize("message", [None, "", "literal {thing}"])
    def test_init__records_scope_without_changing_literal_message(self, message: str | None) -> None:
        details: dict[str, object] = {"thing": "state {literal}"}

        with error_scope("compile", internal=True), error_scope("input {name}", internal=True):
            error = BrokenState(message, details=details)

        expected = "Broken state {literal}" if message is None else message
        assert error.message == str(error) == expected
        assert error.args == (expected,)
        assert error.details == details
        assert error.__notes__ == ["Scope: compile > input {name}"]
        assert not hasattr(InternalError("unscoped"), "__notes__")


class OperationFailure(EnvironmentError):
    code: str = "operation_failure"
    message: str = "Operation failed"


class TestErrorScope:
    def test_nested_scopes_restore_previous_labels(self) -> None:
        scope = error_scope("  outer  ", environment=True)
        unscoped = OperationFailure()
        assert unscoped.scope == ()

        with scope:
            assert unscoped.scope == ()
            assert not hasattr(InternalError(), "__notes__")
            with error_scope("first", environment=True):
                first = OperationFailure()
                assert first.scope == ("outer", "first")

            assert OperationFailure().scope == ("outer",)
            with error_scope("second", environment=True):
                second = OperationFailure()
                assert second.scope == ("outer", "second")

        assert OperationFailure().scope == ()
        assert first.scope == ("outer", "first")
        assert second.scope == ("outer", "second")

    def test_selected_targets_have_independent_stacks(self) -> None:
        with error_scope("implementation", internal=True):
            assert OperationFailure().scope == ()
            assert InternalError().__notes__ == ["Scope: implementation"]

            with error_scope("configuration", environment=True):
                assert OperationFailure().scope == ("configuration",)
                assert InternalError().__notes__ == ["Scope: implementation"]

                with error_scope("shared", internal=True, environment=True):
                    assert OperationFailure().scope == ("configuration", "shared")
                    assert InternalError().__notes__ == ["Scope: implementation > shared"]

                assert OperationFailure().scope == ("configuration",)
                assert InternalError().__notes__ == ["Scope: implementation"]

            assert OperationFailure().scope == ()
            assert InternalError().__notes__ == ["Scope: implementation"]

        assert OperationFailure().scope == ()
        assert not hasattr(InternalError(), "__notes__")

    @pytest.mark.parametrize("label", ["", " \t\n "])
    def test_blank_labels_add_no_context(self, label: str) -> None:
        with error_scope(label, internal=True, environment=True):
            assert OperationFailure().scope == ()
            assert not hasattr(InternalError(), "__notes__")
            with (
                error_scope("outer", internal=True, environment=True),
                error_scope(label, internal=True, environment=True),
            ):
                assert OperationFailure().scope == ("outer",)
                assert InternalError().__notes__ == ["Scope: outer"]

    @pytest.mark.parametrize("label", ["invalid", " "])
    def test_no_target_is_rejected_without_changing_stacks(self, label: str) -> None:
        with error_scope("implementation", internal=True), error_scope("configuration", environment=True):
            with pytest.raises(ErrorScopeTargetRequired) as caught:
                with error_scope(label):
                    pytest.fail("An error scope without a target must not enter.")

            assert caught.value.__notes__ == ["Scope: implementation"]
            assert OperationFailure().scope == ("configuration",)
            assert InternalError().__notes__ == ["Scope: implementation"]

        assert OperationFailure().scope == ()
        assert not hasattr(InternalError(), "__notes__")

    @pytest.mark.parametrize("failure", [ValueError("failure"), SystemExit(1)])
    def test_exception_restores_outer_scope_and_propagates(self, failure: BaseException) -> None:
        with error_scope("implementation", internal=True), error_scope("configuration", environment=True):
            with pytest.raises(type(failure)) as caught:
                with error_scope("inner", internal=True, environment=True):
                    raise failure

            assert caught.value == failure
            assert OperationFailure().scope == ("configuration",)
            assert InternalError().__notes__ == ["Scope: implementation"]

        assert OperationFailure().scope == ()
        assert not hasattr(InternalError(), "__notes__")

    def test_decorator_uses_active_scope_for_each_call(self) -> None:
        @error_scope("compile", internal=True, environment=True)
        def operation(count: int, *, label: str) -> tuple[int, OperationFailure]:
            assert InternalError().__notes__ == ["Scope: compile"]
            with error_scope(label, environment=True):
                return count + 1, OperationFailure()

        with error_scope("project", environment=True):
            count, first = operation(1, label="first")

        next_count, second = operation(count, label="second")

        assert next_count == 3
        assert first.scope == ("project", "compile", "first")
        assert second.scope == ("compile", "second")
        assert OperationFailure().scope == ()
        assert not hasattr(InternalError(), "__notes__")

    def test_decorator_without_a_target_rejects_calls(self) -> None:
        @error_scope("invalid", internal=False, environment=False)
        def operation() -> None:
            pytest.fail("An error scope without a target must not enter.")

        with pytest.raises(ErrorScopeTargetRequired) as caught:
            operation()

        assert not hasattr(caught.value, "__notes__")
        assert OperationFailure().scope == ()
        assert not hasattr(InternalError(), "__notes__")

    def test_decorator_restores_scope_after_exception(self) -> None:
        failure = RuntimeError("failure")

        @error_scope("compile", internal=True, environment=True)
        def operation() -> None:
            assert OperationFailure().scope == ("configuration", "compile")
            assert InternalError().__notes__ == ["Scope: implementation > compile"]
            raise failure

        with error_scope("implementation", internal=True), error_scope("configuration", environment=True):
            with pytest.raises(RuntimeError) as caught:
                operation()

            assert caught.value == failure
            assert OperationFailure().scope == ("configuration",)
            assert InternalError().__notes__ == ["Scope: implementation"]

        assert OperationFailure().scope == ()
        assert not hasattr(InternalError(), "__notes__")

    def test_concurrent_tasks_have_independent_stacks(self) -> None:
        async def operation(label: str) -> tuple[tuple[str, ...], list[str]]:
            with error_scope(label, internal=True, environment=True):
                await asyncio.sleep(0)
                return OperationFailure().scope, InternalError().__notes__

        async def run() -> None:
            with error_scope("implementation", internal=True), error_scope("configuration", environment=True):
                first, second = await asyncio.gather(operation("first"), operation("second"))

                assert first == (("configuration", "first"), ["Scope: implementation > first"])
                assert second == (("configuration", "second"), ["Scope: implementation > second"])
                assert OperationFailure().scope == ("configuration",)
                assert InternalError().__notes__ == ["Scope: implementation"]

            assert OperationFailure().scope == ()
            assert not hasattr(InternalError(), "__notes__")

        asyncio.run(run())


class ResourceUnavailable(EnvironmentError):
    code: str = "resource_unavailable"
    message: str = "Resource {error.path}: {error.reason}"
    path: Path
    reason: str


class ReportedProblem(ResourceUnavailable):
    cli_exit_code: ClassVar[ExitCode] = ExitCode.success


class ArgumentRejected(ResourceUnavailable):
    cli_exit_code: ClassVar[ExitCode] = ExitCode.invalid_arguments


class ConfigurationRejected(ResourceUnavailable):
    cli_exit_code: ClassVar[ExitCode] = ExitCode.configuration_error


class TestEnvironmentError:
    @pytest.mark.parametrize("error_type", [ResourceUnavailable, ReportedProblem])
    def test_cli_exit_code__is_not_serialized(self, error_type: type[ResourceUnavailable]) -> None:
        error = error_type(path=Path("resource.txt"), reason="denied")

        assert "cli_exit_code" not in error.model_dump()
        assert "cli_exit_code" not in error.as_record()
        assert error_type.from_json(error.to_json()).cli_exit_code == error.cli_exit_code

    def test_format_message__substitutes_typed_context(self) -> None:
        error = ResourceUnavailable(path=Path("resource.txt"), reason="access denied")

        assert error.format_message() == "Resource resource.txt: access denied"

    def test_format_message__preserves_whitespace_in_template_and_context(self) -> None:
        error = ResourceUnavailable(
            path=Path("resource.txt"),
            message="  Resource {error.path}: {error.reason}\n",
            reason="  café\n  {literal}\n",
        )

        assert error.format_message() == "  Resource resource.txt:   café\n  {literal}\n\n"

    def test_as_record__keeps_captured_scope_separate_from_message(self) -> None:
        with error_scope("project", environment=True), error_scope("input {name}", environment=True):
            error = ResourceUnavailable(path=Path("resource.txt"), reason="denied {literal}")

        with error_scope("reporting", environment=True):
            assert error.format_message() == "Resource resource.txt: denied {literal}"
            assert error.scope == ("project", "input {name}")

        assert error.message == "Resource {error.path}: {error.reason}"
        assert error.as_record() == {
            "type": "error",
            "code": "resource_unavailable",
            "message": "Resource resource.txt: denied {literal}",
            "path": "resource.txt",
            "reason": "denied {literal}",
            "scope": ["project", "input {name}"],
        }

    def test_format_message__preserves_empty_message_with_scope(self) -> None:
        with error_scope("validation", environment=True):
            error = ResourceUnavailable(path=Path("resource.txt"), reason="denied", message="")

        assert error.format_message() == ""
        assert error.scope == ("validation",)

    def test_replace__copies_preserve_captured_scope(self) -> None:
        with error_scope("source", environment=True):
            error = ResourceUnavailable(path=Path("resource.txt"), reason="denied")

        with error_scope("copying", environment=True):
            copied = error.model_copy()
            replaced = error.replace(reason="missing")

        assert copied.scope == replaced.scope == error.scope == ("source",)
        assert copied.format_message() == error.format_message() == "Resource resource.txt: denied"
        assert replaced.format_message() == "Resource resource.txt: missing"

    def test_to_json__empty_scope_is_omitted(self) -> None:
        unscoped = ResourceUnavailable(path=Path("resource.txt"), reason="denied")

        assert "scope" not in unscoped.model_dump()
        assert "scope" not in json.loads(unscoped.to_json())
        assert "scope" not in unscoped.as_record()

        with error_scope("reconstruction", environment=True):
            restored = ResourceUnavailable.from_json(unscoped.to_json())

        assert restored.scope == ("reconstruction",)

    def test_to_json__nonempty_scope_survives_reconstruction(self) -> None:
        with error_scope("source", environment=True), error_scope("input {name}", environment=True):
            scoped = ResourceUnavailable(path=Path("resource.txt"), reason="denied")

        assert json.loads(scoped.to_json())["scope"] == ["source", "input {name}"]

        with error_scope("reconstruction", environment=True):
            restored = ResourceUnavailable.from_json(scoped.to_json())

        assert restored == scoped
        assert restored.scope == ("source", "input {name}")

    @pytest.mark.parametrize("scope", [(), ("provided", "scope")])
    def test_init__explicit_scope_overrides_ambient_capture(self, scope: tuple[str, ...]) -> None:
        with error_scope("ambient", environment=True):
            error = ResourceUnavailable(path=Path("resource.txt"), reason="denied", scope=scope)

        assert error.scope == scope

    def test_as_record__serializes_context_without_template_fields(self) -> None:
        error = ResourceUnavailable(
            path=Path("resource.txt"), reason="access denied", ways_to_fix=["Check {error.path}"]
        )

        assert error.as_record() == {
            "type": "error",
            "code": "resource_unavailable",
            "message": "Resource resource.txt: access denied",
            "path": "resource.txt",
            "reason": "access denied",
        }

    def test_with_cause__keeps_debugging_context_private(self) -> None:
        cause = PermissionError("access denied")
        error = ResourceUnavailable(path=Path("resource.txt"), reason=str(cause))
        original_record = error.as_record()

        returned = error.with_cause(cause)

        assert returned == error
        assert error.cause == cause
        assert error.as_record() == original_record
        assert "cause" not in error.model_dump_json()

    def test_cause__without_original_exception(self) -> None:
        error = ResourceUnavailable(path=Path("resource.txt"), reason="not configured")

        assert error.cause is None


class TestFieldValidationError:
    def test_str__formats_the_diagnostic_with_its_context(self) -> None:
        diagnostic = ResourceUnavailable(path=Path("data.txt"), reason="denied")

        assert str(FieldValidationError(diagnostic)) == diagnostic.format_message()


class TestExitCodeForErrors:
    @pytest.mark.parametrize(
        ("error_types", "expected"),
        [
            ([], 0),
            ([ReportedProblem, ReportedProblem], 0),
            ([ResourceUnavailable], 3),
            ([ArgumentRejected], 1),
            ([ConfigurationRejected], 2),
            ([ReportedProblem, ArgumentRejected], 1),
            ([ArgumentRejected, ConfigurationRejected], 2),
            ([ConfigurationRejected, ArgumentRejected], 2),
            ([ArgumentRejected, ConfigurationRejected, ResourceUnavailable, ReportedProblem], 3),
            ([ReportedProblem, ResourceUnavailable, ConfigurationRejected, ArgumentRejected], 3),
        ],
    )
    def test_highest_code_without_changing_errors(
        self, error_types: list[type[ResourceUnavailable]], expected: int
    ) -> None:
        errors: EnvironmentErrors = [
            error_type(path=Path(f"resource-{index}.txt"), reason="denied")
            for index, error_type in enumerate(error_types)
        ]
        records = [error.as_record() for error in errors]

        result = exit_code_for_errors(errors)

        assert result == expected
        assert [error.as_record() for error in errors] == records


class TestEnvironmentErrorsProxy:
    @pytest.mark.parametrize("reasons", [[], ["unavailable", "access denied"]])
    def test_init__retains_original_error_list(self, reasons: list[str]) -> None:
        errors: EnvironmentErrors = [
            ResourceUnavailable(path=Path("resource.txt"), reason=reason) for reason in reasons
        ]

        proxy = EnvironmentErrorsProxy(errors)

        assert proxy.details == {"errors": errors}

        errors.append(ResourceUnavailable(path=Path("other.txt"), reason="missing"))

        assert proxy.details == {"errors": errors}

    def test_init__scope_note_preserves_failure_payload(self) -> None:
        with error_scope("source", environment=True):
            errors: EnvironmentErrors = [OperationFailure()]

        with error_scope("callback", internal=True):
            proxy = EnvironmentErrorsProxy(errors)

        assert proxy.__notes__ == ["Scope: callback"]
        assert proxy.details == {"errors": errors}
        errors.append(OperationFailure())
        assert proxy.details == {"errors": errors}
        assert errors[0].scope == ("source",)
