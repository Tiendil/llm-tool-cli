import pydantic
import pytest

from llm_tool_cli.subprocesses import CommandArguments, CommandTemplate, resolve_arguments
from llm_tool_cli.subprocesses.errors import InvalidCommandArgument


class TestValidateCommand:
    @pytest.mark.parametrize(
        "value", [["./tool", "", " spaced ", "$HOME", "$"], ("./tool", "", " spaced ", "$HOME", "$")]
    )
    def test_preserves_literal_arguments_as_a_tuple(self, value: object) -> None:
        command = pydantic.TypeAdapter(CommandArguments).validate_python(value)

        assert command == ("./tool", "", " spaced ", "$HOME", "$")

    @pytest.mark.parametrize("value", ["tool", [], ["", "tool"]])
    def test_requires_a_sequence_with_an_executable(self, value: object) -> None:
        with pytest.raises(pydantic.ValidationError):
            pydantic.TypeAdapter(CommandArguments).validate_python(value)


class TestValidateArgument:
    @pytest.mark.parametrize(
        ("command", "index"), [(["tool", 1], 1), (["tool", b"raw"], 1), (["bad\x00path"], 0), (["tool", "a\x00b"], 1)]
    )
    def test_requires_nul_free_strings(self, command: list[object], index: int) -> None:
        with pytest.raises(pydantic.ValidationError) as caught:
            pydantic.TypeAdapter(CommandArguments).validate_python(command)

        (error,) = caught.value.errors()
        assert error["loc"] == (index,)


class TestValidateReference:
    def test_template_preserves_valid_references_without_resolving_them(self) -> None:
        arguments = ["$executable", "$task_id", "$actor_id", "--name=$name", "{name}", ""]

        assert pydantic.TypeAdapter(CommandTemplate).validate_python(arguments) == tuple(arguments)

    @pytest.mark.parametrize(
        ("value", "index"),
        [
            (["$"], 0),
            (["tool", "$task.id"], 1),
            (["tool", "$actor-id"], 1),
            (["tool", "$name/suffix"], 1),
            (["tool", "$valid", "$bad name"], 2),
        ],
    )
    def test_template_rejects_malformed_references(self, value: list[str], index: int) -> None:
        with pytest.raises(pydantic.ValidationError) as caught:
            pydantic.TypeAdapter(CommandTemplate).validate_python(value)

        (error,) = caught.value.errors()
        assert error["loc"] == (index,)


class TestResolveArguments:
    def test_accepts_an_empty_argument_sequence(self) -> None:
        assert resolve_arguments([], {}).unwrap() == []

    def test_preserves_order_empty_items_and_whitespace(self) -> None:
        arguments = ("", " before ", "$empty", "$value", "  ")

        assert resolve_arguments(arguments, {"empty": "", "value": " after "}).unwrap() == [
            "",
            " before ",
            "",
            " after ",
            "  ",
        ]

    def test_substitutes_whole_arguments_once_including_repeated_names(self) -> None:
        arguments = ["$task_id", "$actor_id", "$_step2", "$task_id"]
        variables = {"task_id": "$actor_id", "actor_id": "Jane Doe", "_step2": "x\ny"}

        assert resolve_arguments(arguments, variables).unwrap() == ["$actor_id", "Jane Doe", "x\ny", "$actor_id"]

    def test_missing_variable_does_not_fall_back_to_the_environment(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("NAME", "from environment")

        (error,) = resolve_arguments(["$NAME"], {"name": "different case"}).unwrap_err()

        assert isinstance(error, InvalidCommandArgument)
        assert error.index == 0
        assert "NAME" in error.reason

    @pytest.mark.parametrize(
        ("arguments", "variables"),
        [
            (["before", "bad\x00argument"], {}),
            (["before", "$value"], {"value": "bad\x00value"}),
            (["before", 1], {}),
            (["before", "$value"], {"value": False}),
        ],
    )
    def test_rejects_non_string_and_nul_containing_arguments_and_values(
        self, arguments: list[str], variables: dict[str, str]
    ) -> None:
        (error,) = resolve_arguments(arguments, variables).unwrap_err()

        assert isinstance(error, InvalidCommandArgument)
        assert error.index == 1
        assert error.reason


class TestVariableName:
    def test_leaves_embedded_dollars_braces_and_shell_patterns_literal(self) -> None:
        arguments = ["--name=$name", "--task=$task.id", " $name", "{name}", "literal:${name}", "~", "*.py"]

        assert resolve_arguments(arguments, {"name": "value"}).unwrap() == arguments

    @pytest.mark.parametrize(
        "argument", ["$", "$$name", "${name}", "$9name", "$task.id", "$actor-id", "$a b", "$a/b", "$é", "$(command)"]
    )
    def test_reports_the_first_malformed_reference(self, argument: str) -> None:
        variables = {argument[1:]: "value", "name": "value"}
        (error,) = resolve_arguments(["before", argument, "$missing"], variables).unwrap_err()

        assert isinstance(error, InvalidCommandArgument)
        assert error.index == 1
        assert repr(argument) in error.reason
        assert "Start with" not in error.reason
