from pathlib import Path
from typing import Annotated, Literal

import pydantic
import pytest

from llm_tool_cli.config import BaseConfig, errors, load_config
from llm_tool_cli.config.fields import ConfigVersion, SessionDir, validate_relative_project_path
from llm_tool_cli.core.entities import ToolName
from llm_tool_cli.core.settings import StaticConfig, static_config
from llm_tool_cli.paths import RelativeProjectPath


class ExampleConfig(BaseConfig[Literal[1]]):
    session_dir: SessionDir = RelativeProjectPath(Path(".session/example"))


class TestUnwrapAnnotation:
    @pytest.mark.parametrize(
        ("text", "error_type"), [("", errors.MissingVersion), ("version = 1", errors.UnsupportedVersion)]
    )
    @pytest.mark.parametrize("use_alias", [False, True])
    def test_standalone_version_field(
        self, tmp_path: Path, text: str, error_type: type[errors.ValidationFailed], use_alias: bool
    ) -> None:
        type Version = ConfigVersion[Literal[2]]

        class Config(pydantic.BaseModel):
            version: ConfigVersion[Literal[2]]

        class AliasedConfig(pydantic.BaseModel):
            version: Version

        path = tmp_path / "custom.toml"
        path.write_text(text, encoding="utf-8")

        with static_config.scope(StaticConfig(tool_name=ToolName("example"))):
            (failure,) = load_config(path, AliasedConfig if use_alias else Config).unwrap_err()

        assert isinstance(failure, error_type)
        assert " ".join(failure.ways_to_fix).count("example skill migrations") == 1


class TestHasVersionField:
    def test_application_owned_version_field_keeps_generic_diagnostics(self, tmp_path: Path) -> None:
        class Config(pydantic.BaseModel):
            version: Literal[2]

        path = tmp_path / "custom.toml"
        path.touch()

        (failure,) = load_config(path, Config).unwrap_err()

        assert isinstance(failure, errors.ValidationFailed)
        assert not failure.ways_to_fix

    @pytest.mark.parametrize("text", ["", "revision = 1"])
    def test_version_field_with_a_different_name_keeps_generic_diagnostics(self, tmp_path: Path, text: str) -> None:
        class Config(pydantic.BaseModel):
            revision: ConfigVersion[Literal[2]]

        path = tmp_path / "custom.toml"
        path.write_text(text, encoding="utf-8")

        (failure,) = load_config(path, Config).unwrap_err()

        assert isinstance(failure, errors.ValidationFailed)
        assert not failure.ways_to_fix


class TestDeclaredVersion:
    @pytest.mark.parametrize(
        "declaration",
        [
            ConfigVersion[int],
            ConfigVersion[Annotated[int, pydantic.Field(gt=0)]],
            ConfigVersion[Literal[2, 4]],
            ConfigVersion[Literal[True]],
        ],
        ids=["integer", "range", "multiple", "boolean"],
    )
    def test_requires_one_integer_literal(self, declaration: object) -> None:
        with pytest.raises(errors.InvalidVersionDeclaration):
            pydantic.TypeAdapter(declaration)

    @pytest.mark.parametrize("text", ["", "version = 2"])
    @pytest.mark.parametrize(
        "schema",
        [
            BaseConfig,
            pydantic.create_model("Config", version=(ConfigVersion, ...)),
            pydantic.create_model("WithDefault", version=(ConfigVersion, 2)),
            pydantic.create_model("WithSibling", version=(ConfigVersion, ...), name=(str, ...)),
        ],
        ids=["base", "standalone", "default", "required-sibling"],
    )
    def test_loading_requires_a_bound_version(
        self, tmp_path: Path, text: str, schema: type[pydantic.BaseModel]
    ) -> None:
        path = tmp_path / "custom.toml"
        path.write_text(text, encoding="utf-8")

        with pytest.raises(errors.InvalidVersionDeclaration):
            load_config(path, schema)

    def test_accepts_an_annotated_literal_alias(self) -> None:
        type Version = Literal[2]
        adapter: pydantic.TypeAdapter[int] = pydantic.TypeAdapter(
            ConfigVersion[Annotated[Version, pydantic.Field(gt=0)]]
        )

        assert adapter.validate_python(2) == 2
        with pytest.raises(pydantic.ValidationError) as failure:
            adapter.validate_python(1)

        assert "Unsupported configuration version 1" in failure.value.errors()[0]["msg"]
        assert "supported version: 2" in failure.value.errors()[0]["msg"]


class TestConfigVersionSchema:
    def test_accepts_supported_integer(self) -> None:
        assert pydantic.TypeAdapter(ConfigVersion[Literal[1]]).validate_python(1) == 1

    @pytest.mark.parametrize("value", [True, False, 1.0, "1", "", None, []])
    def test_rejects_wrong_types_before_conversion(self, value: object) -> None:
        with pytest.raises(pydantic.ValidationError) as failure:
            pydantic.TypeAdapter(ConfigVersion[Literal[1]]).validate_python(value)

        detail = failure.value.errors()[0]
        assert detail["type"] == "value_error"
        assert "integer" in detail["msg"]
        assert repr(value) in detail["msg"]

    @pytest.mark.parametrize("value", [-1, 0, 2])
    def test_reports_unsupported_version_and_supported_version(self, value: int) -> None:
        with pytest.raises(pydantic.ValidationError) as failure:
            pydantic.TypeAdapter(ConfigVersion[Literal[1]]).validate_python(value)

        detail = failure.value.errors()[0]
        assert detail["type"] == "value_error"
        assert "Unsupported configuration version" in detail["msg"]
        assert str(value) in detail["msg"]
        assert "supported version: 1" in detail["msg"]

    def test_copy_preserves_standalone_version_diagnostic(self, tmp_path: Path) -> None:
        class Config(pydantic.BaseModel):
            version: ConfigVersion[Literal[2]]

        path = tmp_path / "custom.toml"
        path.write_text("version = 1", encoding="utf-8")
        (failure,) = load_config(path, Config).unwrap_err()
        assert isinstance(failure, errors.UnsupportedVersion)
        assert isinstance(failure.cause, pydantic.ValidationError)
        original = failure.cause.errors()[0]["ctx"]["error"]

        copied = failure.replace()

        assert isinstance(copied.cause, pydantic.ValidationError)
        (detail,) = copied.cause.errors()
        assert detail["loc"] == ("version",)
        validator_error = detail["ctx"]["error"]
        assert isinstance(validator_error, errors.ConfigValidationError)
        assert str(validator_error) == str(original)
        assert validator_error.args == original.args == (str(original),)
        assert isinstance(validator_error.make_error(path, copied.cause), errors.UnsupportedVersion)


class TestValidateRelativeProjectPath:
    def test_existing_config_hook_accepts_relative_path(self) -> None:
        path = RelativeProjectPath(Path("state"))

        assert validate_relative_project_path(path) == path

    def test_existing_config_hook_rejects_parent_reference(self) -> None:
        with pytest.raises(ValueError):
            validate_relative_project_path(RelativeProjectPath(Path("../state")))


class TestSessionDir:
    def test_reuses_relative_path_validation_and_preserves_literal_text(self) -> None:
        value = " directory / state "

        assert pydantic.TypeAdapter(SessionDir).validate_python(value) == Path(value)

    @pytest.mark.parametrize("value", ["/outside", "nested/../outside"])
    def test_rejects_absolute_paths_and_parent_references(self, value: str) -> None:
        with pytest.raises(pydantic.ValidationError):
            pydantic.TypeAdapter(SessionDir).validate_python(value)


class TestConfigurationFields:
    def test_load_config__tool_can_select_another_version(self, tmp_path: Path) -> None:
        schema = BaseConfig[Literal[2]]
        path = tmp_path / "config.toml"
        path.write_text("version = 2\n", encoding="utf-8")

        config = load_config(path, schema).unwrap()

        assert config.version == 2
        assert schema.from_json(config.to_json()) == config

    def test_load_config__relative_directory_round_trip_without_creating_storage(self, tmp_path: Path) -> None:
        path = tmp_path / "config.toml"
        path.write_text('version = 1\nsession_dir = "./custom/./state"\n', encoding="utf-8")

        config = load_config(path, ExampleConfig).unwrap()

        assert config.model_dump(mode="json") == {"version": 1, "session_dir": "custom/state"}
        assert ExampleConfig.from_json(config.to_json()) == config
        assert not (tmp_path / "custom").exists()

    @pytest.mark.parametrize("session_dir", ["/outside", "nested/../outside"])
    def test_load_config__invalid_session_dir_uses_shared_diagnostic(self, tmp_path: Path, session_dir: str) -> None:
        path = tmp_path / "config.toml"
        path.write_text(f'version = 1\nsession_dir = "{session_dir}"\n', encoding="utf-8")

        failure = load_config(path, ExampleConfig).unwrap_err()[0]

        assert isinstance(failure, errors.ValidationFailed)
        assert failure.path == path
        assert isinstance(failure.cause, pydantic.ValidationError)
        detail = failure.cause.errors()[0]
        assert detail["loc"] == ("session_dir",)
        assert detail["msg"] in failure.reason

    @pytest.mark.parametrize(
        ("version", "message"),
        [
            ("2", "Unsupported configuration version 2; supported version: 1."),
            ('"1"', "Configuration version must be an integer"),
            ("true", "Configuration version must be an integer"),
            ("1.0", "Configuration version must be an integer"),
        ],
    )
    def test_load_config__reports_version_error_before_invalid_session_dir(
        self, tmp_path: Path, version: str, message: str
    ) -> None:
        path = tmp_path / "config.toml"
        path.write_text(f'version = {version}\nsession_dir = "/outside"\n', encoding="utf-8")

        (failure,) = load_config(path, ExampleConfig).unwrap_err()

        assert isinstance(failure, errors.ValidationFailed)
        assert failure.path == path
        assert isinstance(failure.cause, pydantic.ValidationError)
        (detail,) = failure.cause.errors()
        assert message in detail["msg"]
        assert detail["msg"] in failure.reason
