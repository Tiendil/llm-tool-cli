from pathlib import Path
from typing import Literal

import pydantic
import pytest

from llm_tool_cli.config import BaseConfig, errors
from llm_tool_cli.config.fields import ConfigVersion, SessionDir


class TestBaseConfig:
    def test_rejects_multiple_supported_versions(self) -> None:
        with pytest.raises(errors.InvalidVersionDeclaration):

            class Config(BaseConfig[Literal[2, 4]]):
                pass

    def test_model_validate__rejects_replacing_the_shared_field_with_int(self) -> None:
        config = pydantic.create_model("Config", __base__=BaseConfig[Literal[2]], version=(int, ...))

        with pytest.raises(errors.InvalidVersionDeclaration):
            config.model_validate({"version": 2})

    def test_model_validate__uses_specialized_versions(self) -> None:
        version_two = BaseConfig[Literal[2]]
        version_three = BaseConfig[Literal[3]]

        assert version_two.model_validate({"version": 2}).version == 2
        assert version_three.model_validate({"version": 3}).version == 3

        with pytest.raises(pydantic.ValidationError) as failure:
            version_three.model_validate({"version": 2})

        assert "supported version: 3" in failure.value.errors()[0]["msg"]

    @pytest.mark.parametrize(
        ("version_data", "message"),
        [
            ({}, "Configuration version is required."),
            ({"version": 1}, "Unsupported configuration version 1"),
            ({"version": True}, "Configuration version must be an integer; received True."),
        ],
    )
    def test_model_validate__rejects_version_before_sibling_validation(
        self, version_data: dict[str, object], message: str
    ) -> None:
        class Config(BaseConfig[Literal[2]]):
            name: str

            @pydantic.field_validator("name", mode="before")
            @classmethod
            def validate_name(cls, _value: object) -> object:
                pytest.fail("The name field must be skipped when version validation fails.")

        with pytest.raises(pydantic.ValidationError) as failure:
            Config.model_validate({"name": "example", **version_data})

        (detail,) = failure.value.errors()
        assert message in detail["msg"]

    def test_model_validate__requires_explicit_version_even_with_a_default(self) -> None:
        class Config(BaseConfig[Literal[2]]):
            version: ConfigVersion[Literal[2]] = 2

        with pytest.raises(pydantic.ValidationError, match="Configuration version is required"):
            Config.model_validate({})

    def test_model_validate__validates_siblings_with_supported_version(self) -> None:
        class Config(BaseConfig[Literal[2]]):
            session_dir: SessionDir

        config = Config.model_validate({"version": 2, "session_dir": "./custom/./state"})

        assert config.version == 2
        assert config.session_dir == Path("custom/state")
