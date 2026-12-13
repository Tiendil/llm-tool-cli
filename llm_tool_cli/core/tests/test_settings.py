from contextvars import Context
from pathlib import Path

import pydantic
import pytest

from llm_tool_cli.core import settings
from llm_tool_cli.core.entities import BaseEntity, ToolName
from llm_tool_cli.core.errors import ContextValueAlreadySet, ContextValueNotSet
from llm_tool_cli.core.settings import ConfigFilename, initialize
from llm_tool_cli.core.tests.fixtures import isolated_settings

__all__ = ["isolated_settings"]

pytestmark = pytest.mark.usefixtures("isolated_settings")


class FilenameModel(BaseEntity):
    filename: ConfigFilename


class TestConfigFilename:
    @pytest.mark.parametrize("value", ["tool.toml", " tool.toml ", " ", ".hidden", "~literal"])
    def test_type_adapter_accepts_literal_filename(self, value: str) -> None:
        assert pydantic.TypeAdapter(ConfigFilename).validate_python(value) == value

    @pytest.mark.parametrize(
        "value",
        [
            "",
            ".",
            "..",
            "/tool.toml",
            "nested/tool.toml",
            "./tool.toml",
            "tool.toml/",
            "nested/../tool.toml",
            b"tool.toml",
            Path("tool.toml"),
        ],
    )
    def test_type_adapter_rejects_invalid_filename(self, value: object) -> None:
        with pytest.raises(pydantic.ValidationError):
            pydantic.TypeAdapter(ConfigFilename).validate_python(value)

    def test_model_preserves_literal_filename(self) -> None:
        model = FilenameModel.model_validate({"filename": " tool config.toml "})

        assert model.model_dump(mode="json") == {"filename": " tool config.toml "}
        assert FilenameModel.from_json(model.to_json()) == model

    def test_direct_typed_construction_remains_unchecked(self) -> None:
        assert ConfigFilename("nested/tool.toml") == "nested/tool.toml"


class TestInitialize:
    @pytest.mark.parametrize(("name", "expected"), [("tool", "tool"), ("  demo-tool-2  ", "demo-tool-2")])
    def test_installs_normalized_name(self, name: str, expected: str) -> None:
        initialize(name=ToolName(name))

        assert settings.static_config.get().tool_name == expected

    def test_same_name_is_idempotent(self) -> None:
        initialize(name=ToolName("tool"))
        initialize(name=ToolName(" tool "))

        assert settings.static_config.get().tool_name == "tool"

    def test_same_application_settings_are_idempotent(self) -> None:
        initialize(name=ToolName("tool"), config_filename=ConfigFilename("tool.toml"))
        initialize(name=ToolName("tool"), config_filename=ConfigFilename("tool.toml"))

        assert settings.static_config.get().config_filename == "tool.toml"

    @pytest.mark.parametrize("filename", [None, ConfigFilename("other.toml")])
    def test_conflicting_filename_preserves_original(self, filename: ConfigFilename | None) -> None:
        initialize(name=ToolName("tool"), config_filename=ConfigFilename("tool.toml"))

        with pytest.raises(ContextValueAlreadySet) as caught:
            initialize(name=ToolName("tool"), config_filename=filename)

        assert caught.value.details == {"name": "static_config"}
        assert settings.static_config.get().config_filename == "tool.toml"

    def test_conflicting_name_preserves_original(self) -> None:
        initialize(name=ToolName("tool"))

        with pytest.raises(ContextValueAlreadySet) as caught:
            initialize(name=ToolName("other"))

        assert caught.value.details == {"name": "static_config"}
        assert settings.static_config.get().tool_name == "tool"

    def test_initialization_uses_current_execution_context(self) -> None:
        initialize(name=ToolName("outer"))
        execution = Context()

        with pytest.raises(ContextValueNotSet) as caught:
            execution.run(settings.static_config.get)

        assert caught.value.details == {"name": "static_config"}
        execution.run(initialize, name=ToolName("inner"))

        assert execution.run(settings.static_config.get).tool_name == "inner"
        assert settings.static_config.get().tool_name == "outer"


class TestStaticConfig:
    @pytest.mark.parametrize("filename", [" tool.toml ", " ", " .. "])
    def test_normalizes_identity_and_preserves_literal_filename(self, filename: str) -> None:
        value = settings.StaticConfig.model_validate({"tool_name": " sample ", "config_filename": filename})
        assert isinstance(value.tool_name, ToolName)
        assert value.model_dump(mode="json") == {"tool_name": "sample", "config_filename": filename}

    @pytest.mark.parametrize("name", ["", "Tool", "two words", "café", "tool_name", "tool--name", "a/b"])
    def test_rejects_names_outside_the_slug_contract(self, name: str) -> None:
        with pytest.raises(pydantic.ValidationError):
            settings.StaticConfig.model_validate({"tool_name": name})

    @pytest.mark.parametrize("filename", ["", ".", "..", "nested/tool.toml", " tool.toml/ "])
    def test_rejects_invalid_default_configuration_filename(self, filename: str) -> None:
        with pytest.raises(pydantic.ValidationError):
            settings.StaticConfig.model_validate({"tool_name": "tool", "config_filename": filename})
