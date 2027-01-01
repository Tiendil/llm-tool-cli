import json

import pydantic
import pytest

from llm_tool_cli.core.entities import BaseEntity, CheckedId, Identifier, Slug, VariableName
from llm_tool_cli.core.errors import FieldValidationError, InvalidIdentifierFormat


class _NestedEntity(BaseEntity):
    values: list[int]


class _SampleEntity(BaseEntity):
    name: str = pydantic.Field(min_length=1)
    nested: _NestedEntity


class TestBaseEntity:
    def test_model_config__preserves_strings(self) -> None:
        entity = _SampleEntity(name="  value  ", nested=_NestedEntity(values=[]))

        assert entity.name == "  value  "

    @pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
    def test_model_config__rejects_non_finite_numbers(self, value: float) -> None:
        class Measurement(BaseEntity):
            value: float

        with pytest.raises(pydantic.ValidationError):
            Measurement(value=value)

    def test_model_config__forbids_extra_fields(self) -> None:
        with pytest.raises(pydantic.ValidationError):
            _SampleEntity.model_validate({"name": "value", "nested": {"values": []}, "extra": True})

    def test_model_config__is_frozen(self) -> None:
        entity = _SampleEntity(name="value", nested=_NestedEntity(values=[]))

        with pytest.raises(pydantic.ValidationError):
            setattr(entity, "name", "changed")

    def test_model_config__round_trips_bytes_as_base64(self) -> None:
        class BinaryEntity(BaseEntity):
            data: bytes

        entity = BinaryEntity(data=b"\xfb\xff")

        json_data = entity.to_json()

        assert json.loads(json_data) == {"data": "-_8="}
        assert BinaryEntity.from_json(json_data) == entity

    @pytest.mark.parametrize("changes", [{}, {"name": "after"}])
    def test_replace__returns_deep_copy_with_changes(self, changes: dict[str, object]) -> None:
        entity = _SampleEntity(name="before", nested=_NestedEntity(values=[1]))

        replaced = entity.replace(**changes)
        replaced.nested.values.append(2)

        assert entity.name == "before"
        assert entity.nested.values == [1]
        assert replaced.name == changes.get("name", "before")
        assert replaced.nested.values == [1, 2]

    def test_replace__does_not_validate_trusted_changes(self) -> None:
        entity = _SampleEntity(name="before", nested=_NestedEntity(values=[]))

        assert entity.replace(name="").name == ""

    def test_to_json__serializes_entity(self) -> None:
        entity = _SampleEntity(name="value", nested=_NestedEntity(values=[1, 2]))

        assert (
            entity.to_json()
            == '{\n  "name": "value",\n  "nested": {\n    "values": [\n      1,\n      2\n    ]\n  }\n}'
        )

    def test_from_json__deserializes_and_validates_entity(self) -> None:
        entity = _SampleEntity.from_json('{"name": "  value  ", "nested": {"values": [1]}}')

        assert entity.name == "  value  "
        assert entity == _SampleEntity(name="  value  ", nested=_NestedEntity(values=[1]))

    @pytest.mark.parametrize("json_data", ["{", '{"name": "value", "nested": {"values": ["invalid"]}}'])
    def test_from_json__rejects_invalid_input(self, json_data: str) -> None:
        with pytest.raises(pydantic.ValidationError):
            _SampleEntity.from_json(json_data)


class TestSlug:
    @pytest.mark.parametrize(
        "value,expected",
        [("a", "a"), ("0", "0"), (" a0-b1-c2 ", "a0-b1-c2"), ("\t docs \n", "docs")],
    )
    def test_new__strips_outer_whitespace_and_preserves_name(self, value: str, expected: str) -> None:
        assert Slug(value) == expected

    @pytest.mark.parametrize(
        "value",
        [
            "",
            " \t\n",
            "UPPER",
            "aB",
            "résumé",
            "日本語",
            "١",
            "a b",
            "a\tb",
            "a\nb",
            "a_b",
            ".",
            " .. ",
            "a.b",
            "-a",
            "a-",
            "a--b",
            "/",
            "\\",
            "a/b",
            "a\\b",
            "a\x00b",
        ],
    )
    def test_new__rejects_invalid_slugs_without_rewriting(self, value: str) -> None:
        with pytest.raises(ValueError):
            Slug(value)

    def test_pydantic_schema__normalizes_and_serializes_as_a_string(self) -> None:
        adapter = pydantic.TypeAdapter(Slug)
        slug = adapter.validate_json('" docs-2 "')

        assert isinstance(slug, Slug)
        assert slug == "docs-2"
        assert adapter.dump_json(slug) == b'"docs-2"'

    @pytest.mark.parametrize("value", ["A", "a_b", "a b", "a--b", "a/b", "é", "", 42, None])
    def test_pydantic_schema__rejects_invalid_input(self, value: object) -> None:
        with pytest.raises(pydantic.ValidationError):
            pydantic.TypeAdapter(Slug).validate_python(value)


class _ItemId(CheckedId):
    prefix = "item"


class TestCheckedId:
    @pytest.mark.parametrize(
        "number,expected",
        [(0, "item-0-a"), (42, "item-42-Q"), (61, "item-61-9"), (62, "item-62-ba")],
    )
    def test_build__produces_canonical_id(self, number: int, expected: str) -> None:
        built = _ItemId.build(number)
        parsed = _ItemId(expected)

        assert isinstance(built, _ItemId)
        assert isinstance(parsed, _ItemId)
        assert built == parsed == expected
        assert built.number == parsed.number == number
        assert _ItemId.is_valid(expected)

    @pytest.mark.parametrize("number", [-1, True, False, 0.0, 1.0])
    def test_build__rejects_invalid_numbers(self, number: int) -> None:
        with pytest.raises(ValueError):
            _ItemId.build(number)

    def test_build__uses_decimal_digits_for_int_subclasses(self) -> None:
        class HexNumber(int):
            def __str__(self) -> str:
                return hex(self)

        assert _ItemId.build(HexNumber(42)) == "item-42-Q"

    def test_build__requires_a_prefix(self) -> None:
        with pytest.raises(ValueError):
            CheckedId.build(0)

    def test_new__preserves_validated_text_from_str_subclasses(self) -> None:
        class MaskedText(str):
            def __str__(self) -> str:
                return "***"

        assert _ItemId(MaskedText("item-42-Q")) == "item-42-Q"

    @pytest.mark.parametrize(
        "value",
        [
            "",
            "Item-42-Q",
            "item-42-q",
            "item-x-Q",
            "item-042-Q",
            "item-４２-Q",
            "item--1-b",
            "item-42",
            " item-42-Q",
            "item-42-Q\n",
        ],
    )
    def test_new__rejects_invalid_ids(self, value: str) -> None:
        adapter = pydantic.TypeAdapter(_ItemId)

        assert not _ItemId.is_valid(value)
        with pytest.raises(ValueError):
            _ItemId(value)
        with pytest.raises(pydantic.ValidationError):
            adapter.validate_python(value)
        with pytest.raises(pydantic.ValidationError):
            adapter.validate_json(json.dumps(value))

    @pytest.mark.parametrize("value", [b"item-42-Q", 42, None])
    def test_is_valid__rejects_non_strings(self, value: object) -> None:
        assert not _ItemId.is_valid(value)
        with pytest.raises(pydantic.ValidationError):
            pydantic.TypeAdapter(_ItemId).validate_python(value)

    def test_pydantic_schema__preserves_id_type_and_serializes_as_string(self) -> None:
        adapter = pydantic.TypeAdapter(_ItemId)
        value = "item-42-Q"
        encoded = json.dumps(value).encode()

        for item_id in (adapter.validate_python(value), adapter.validate_json(encoded)):
            assert isinstance(item_id, _ItemId)
            assert item_id == value
            assert adapter.dump_json(item_id) == encoded


class _QualifiedId(Identifier):
    extra_chars = ".-"


class _SimpleId(_QualifiedId):
    extra_chars = ""


class _BracketId(Identifier):
    extra_chars = "]-"


class _Reference(_QualifiedId):
    prefix = "$"


class _ScopedId(Identifier):
    prefix = "ns."


class TestIdentifier:
    @pytest.mark.parametrize(
        "id_type,value",
        [(Identifier, "_"), (Identifier, "aZ_09"), (_QualifiedId, "A.b-2"), (_SimpleId, "A_b2"), (_BracketId, "x]-")],
    )
    def test_parse__preserves_spelling_and_type(self, id_type: type[Identifier], value: str) -> None:
        assert id_type.is_valid(value)
        for identifier in (id_type(value), id_type.parse(value).unwrap()):
            assert isinstance(identifier, id_type)
            assert identifier == value
            assert identifier.name == value

    @pytest.mark.parametrize(
        "id_type,value,name",
        [(VariableName, "$_Task2", "_Task2"), (_Reference, "$A.b-2", "A.b-2"), (_ScopedId, "ns.name_2", "name_2")],
    )
    def test_name__excludes_the_literal_prefix_preserved_in_strings_and_json(
        self, id_type: type[Identifier], value: str, name: str
    ) -> None:
        adapter = pydantic.TypeAdapter(id_type)
        validated = adapter.validate_python(value)
        encoded = adapter.dump_json(validated)

        assert id_type.is_valid(value)
        assert json.loads(encoded) == value
        for identifier in (id_type(value), id_type.parse(value).unwrap(), validated, adapter.validate_json(encoded)):
            assert isinstance(identifier, id_type)
            assert str(identifier) == value
            assert identifier.name == name

    @pytest.mark.parametrize("value", ["", "1a", "a.b", "a-b", " a", "a\n", "a b", "é", "aé", "a９"])
    def test_new__rejects_invalid_spelling(self, value: str) -> None:
        assert not Identifier.is_valid(value)
        with pytest.raises(ValueError):
            Identifier(value)

    @pytest.mark.parametrize(
        "id_type,value",
        [
            (_QualifiedId, ".a"),
            (_QualifiedId, "-a"),
            (_QualifiedId, "a:b"),
            (_QualifiedId, " a.b "),
            (_BracketId, "]a"),
            (_BracketId, _QualifiedId("a.b")),
            (_SimpleId, _QualifiedId("a.b")),
            (Identifier, _QualifiedId("a.b")),
            (VariableName, "name"),
            (VariableName, "$task.id"),
            (VariableName, "$actor-id"),
            (_Reference, _QualifiedId("a.b")),
            (_Reference, "$"),
            (_Reference, "$$name"),
            (_Reference, "$.name"),
            (_Reference, "$9name"),
            (_Reference, "$a/b"),
            (_ScopedId, "nsXname"),
            (_ScopedId, "ns.a.b"),
            (_QualifiedId, _Reference("$a.b")),
        ],
    )
    def test_parse__reports_invalid_text_for_target_type(self, id_type: type[Identifier], value: str) -> None:
        expected = InvalidIdentifierFormat(
            id_type=id_type.__name__, value=value, prefix=id_type.prefix, extra_chars=id_type.extra_chars
        )
        adapter = pydantic.TypeAdapter(id_type)

        assert not id_type.is_valid(value)
        with pytest.raises(ValueError):
            id_type(value)
        assert id_type.parse(value).unwrap_err() == [expected]
        with pytest.raises(pydantic.ValidationError) as caught:
            adapter.validate_python(value)
        [detail] = caught.value.errors()
        failure = detail["ctx"]["error"]
        assert isinstance(failure, FieldValidationError)
        assert failure.diagnostic == expected
        with pytest.raises(pydantic.ValidationError):
            adapter.validate_json(json.dumps(value))

    def test_parse__reports_a_prefix_only_when_required(self) -> None:
        [reference] = _Reference.parse("name").unwrap_err()
        [ordinary] = _QualifiedId.parse("9name").unwrap_err()

        assert reference.as_record()["prefix"] == "$"
        assert "$" in reference.format_message()
        assert any("$" in fix.format(error=reference) for fix in reference.ways_to_fix)
        assert "prefix" not in ordinary.as_record()
        assert any("Start with an ASCII letter" in fix.format(error=ordinary) for fix in ordinary.ways_to_fix)

    @pytest.mark.parametrize("value", [b"name", 42, None])
    def test_is_valid__rejects_non_strings(self, value: object) -> None:
        assert not Identifier.is_valid(value)
        with pytest.raises(pydantic.ValidationError):
            pydantic.TypeAdapter(Identifier).validate_python(value)

    @pytest.mark.parametrize("value", ["Name.A-2", _QualifiedId("Name.A-2"), Identifier("Name")])
    def test_pydantic_schema__produces_target_type_and_serializes_as_string(self, value: str) -> None:
        adapter = pydantic.TypeAdapter(_QualifiedId)
        encoded = json.dumps(value).encode()

        for identifier in (adapter.validate_python(value), adapter.validate_json(encoded)):
            assert isinstance(identifier, _QualifiedId)
            assert identifier == value
            assert adapter.dump_json(identifier) == encoded
