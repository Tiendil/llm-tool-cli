import pydantic
import pytest

from llm_tool_cli.tool_cache.entities import CacheMarker


class TestCacheMarker:
    @pytest.mark.parametrize("entry", ["global", "projects/" + "0123456789abcdef" * 4])
    def test_init__accepts_only_cache_entry_paths(self, entry: str) -> None:
        marker = CacheMarker(llm_tool_cli_cache=entry)

        assert marker.model_dump(mode="json") == {"llm_tool_cli_cache": entry}

    @pytest.mark.parametrize(
        "entry",
        [
            "",
            " global ",
            "global/",
            "projects",
            "projects/" + "a" * 63,
            "projects/" + "a" * 65,
            "projects/" + "A" * 64,
            "projects/" + "g" * 64,
            "projects/" + "a" * 64 + "/nested",
            "/projects/" + "a" * 64,
            "a" * 64,
            1,
        ],
    )
    def test_init__rejects_other_paths_and_malformed_hashes(self, entry: object) -> None:
        with pytest.raises(pydantic.ValidationError):
            CacheMarker.model_validate({"llm_tool_cli_cache": entry})

    @pytest.mark.parametrize("values", [{}, {"llm_tool_cli_cache": "global", "extra": True}])
    def test_init__rejects_missing_or_extra_fields(self, values: dict[str, object]) -> None:
        with pytest.raises(pydantic.ValidationError):
            CacheMarker.model_validate(values)
