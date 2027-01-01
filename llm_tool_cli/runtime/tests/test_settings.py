from pathlib import Path

import pydantic
import pytest

from llm_tool_cli.protocol import Protocol
from llm_tool_cli.runtime import RuntimeConfig


class TestRuntimeConfig:
    @pytest.mark.parametrize("value", ["/cache", Path("/cache"), {"root": "/cache"}])
    def test_model_validate__requires_a_cache_instance_in_python(self, value: object) -> None:
        with pytest.raises(pydantic.ValidationError) as caught:
            RuntimeConfig.model_validate({"protocol": Protocol.llm, "cache": value})
        assert caught.value.errors()[0]["loc"] == ("cache",)
