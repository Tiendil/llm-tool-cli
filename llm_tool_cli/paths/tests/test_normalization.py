from pathlib import Path

import pydantic
import pytest

from llm_tool_cli.core.entities import BaseEntity
from llm_tool_cli.paths import (
    ProjectPathId,
    contains_path,
    is_project_path_id,
    join_path,
    normalize_project_path_id,
    project_path_parts,
)
from llm_tool_cli.paths.errors import InvalidProjectPath


class IdentifierModel(BaseEntity):
    identifier: ProjectPathId


class TestProjectPathId:
    @pytest.mark.parametrize("value", ["@/", "@/future/file", "@/ directory / file "])
    def test_type_adapter_accepts_canonical_identifiers(self, value: str) -> None:
        assert pydantic.TypeAdapter(ProjectPathId).validate_python(value) == value

    @pytest.mark.parametrize(
        "value", ["", "file", " @/file", "@//file", "@/a/../file", "@/file/", b"@/file", Path("@/file")]
    )
    def test_type_adapter_rejects_noncanonical_or_nonstring_values(self, value: object) -> None:
        with pytest.raises(pydantic.ValidationError):
            pydantic.TypeAdapter(ProjectPathId).validate_python(value)

    @pytest.mark.parametrize("value", ["@/ directory / file ", "@/a/.. "])
    def test_model_preserves_literal_path_segments(self, value: str) -> None:
        model = IdentifierModel.model_validate({"identifier": value})

        assert model.model_dump(mode="json") == {"identifier": value}
        assert IdentifierModel.from_json(model.to_json()) == model

    @pytest.mark.parametrize("value", [" @/file", "@/a/../file ", "@/a/.."])
    def test_model_rejects_noncanonical_identifiers(self, value: str) -> None:
        with pytest.raises(pydantic.ValidationError):
            IdentifierModel.model_validate({"identifier": value})

    def test_direct_typed_construction_remains_unchecked(self) -> None:
        assert ProjectPathId("@/a/../file") == "@/a/../file"


class TestJoinPath:
    @pytest.mark.parametrize(
        "root,relative,expected",
        [
            ("@/", "@/", "@/"),
            ("@/", "@/docs/guide", "@/docs/guide"),
            ("@/docs", "@/", "@/docs"),
            ("@/docs", "@/guide", "@/docs/guide"),
            ("@/docs", "@/nested/guide", "@/docs/nested/guide"),
            ("@/docs[*]", "@/space ü\tname", "@/docs[*]/space ü\tname"),
            ("@/docs", "@/literal@/guide", "@/docs/literal@/guide"),
            ("@/ directory ", "@/ file ", "@/ directory / file "),
            ("@/a\\b", "@/~/file", "@/a\\b/~/file"),
        ],
    )
    def test_roots_and_literal_segments(self, root: str, relative: str, expected: str) -> None:
        result = join_path(normalize_project_path_id(root).unwrap(), normalize_project_path_id(relative).unwrap())

        assert result == expected


class TestContainsPath:
    @pytest.mark.parametrize(
        "root,path,expected",
        [
            ("@/", "@/", True),
            ("@/", "@/docs/guide", True),
            ("@/docs", "@/", False),
            ("@/docs", "@/docs", True),
            ("@/docs", "@/docs/nested/guide", True),
            ("@/docs", "@/docs-old/guide", False),
            ("@/docs", "@/other/docs", False),
            ("@/docs[*]", "@/docs[*]/space ü\tname", True),
            ("@/docs[*]", "@/docs-a/guide", False),
            ("@/Docs", "@/docs/guide", False),
            ("@/ directory ", "@/ directory / file ", True),
            ("@/a\\b", "@/a\\b/file", True),
            ("@/a", "@/a\\b/file", False),
        ],
    )
    def test_segment_boundaries_and_literal_names(self, root: str, path: str, expected: bool) -> None:
        result = contains_path(normalize_project_path_id(root).unwrap(), normalize_project_path_id(path).unwrap())

        assert result == expected


class TestProjectPathParts:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            ("@/", ()),
            ("@/LICENSE", ("LICENSE",)),
            ("@/notes/Project Plan.md", ("notes", "Project Plan.md")),
            ("@/Case/FILE", ("Case", "FILE")),
            ("@/café/資料", ("café", "資料")),
            ("@/ directory / file ", (" directory ", " file ")),
            ("@/a/.../b", ("a", "...", "b")),
            ("@/~/file", ("~", "file")),
            ("@/a\\b/file", ("a\\b", "file")),
            ("@/name:section", ("name:section",)),
            ("@/src/{**package}/*.[pP][yY]", ("src", "{**package}", "*.[pP][yY]")),
        ],
    )
    def test_extracts_components(self, value: str, expected: tuple[str, ...]) -> None:
        identifier = normalize_project_path_id(value).unwrap()

        assert project_path_parts(identifier) == expected


class TestIsProjectPathId:
    @pytest.mark.parametrize(
        "value",
        [
            "@/",
            "@/README.md",
            "@/README",
            "@/LICENSE",
            "@/Makefile",
            "@/assets",
            "@/assets/archive",
            "@/src/package",
            "@/notes/Проектный план",
            "@/notes/project plan.md",
            "@/Case/FILE",
            "@/ directory / file ",
            "@/a/.../b",
            "@/~/file",
            "@/a\\b/file",
            "@/name:section",
            "@/src/{**package_path}/*.[pP][yY]",
        ],
    )
    def test_accepts_canonical_project_paths(self, value: str) -> None:
        assert is_project_path_id(value)

    @pytest.mark.parametrize(
        "value",
        [
            "",
            "@",
            "@file",
            "file",
            "./file",
            "/project/file",
            " @/file",
            "@/..",
            "@//",
            "@/a/",
            "@/a//",
            "@/../a",
            "@/a/../../a",
        ],
    )
    def test_rejects_malformed_project_paths(self, value: str) -> None:
        assert not is_project_path_id(value)

    @pytest.mark.parametrize("value", ["@/.", "@/a/..", "@/./a", "@/a/.", "@/a/../b", "@/a/b/..", "@//file", "@/a//b"])
    def test_rejects_paths_requiring_normalization(self, value: str) -> None:
        assert not is_project_path_id(value)

    @pytest.mark.parametrize("value", [None, 1, b"@/file", [], {}, Path("@/file")])
    def test_rejects_non_strings(self, value: object) -> None:
        assert not is_project_path_id(value)


class TestNormalizeProjectPathId:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            ("@/", "@/"),
            ("@/.", "@/"),
            ("@/a/..", "@/"),
            ("@/a/../.", "@/"),
            ("@/a/b/../..", "@/"),
            ("@/file", "@/file"),
            ("@//file", "@/file"),
            ("@/a//b", "@/a/b"),
            ("@/a///./b/../c", "@/a/c"),
            ("@/a//..", "@/"),
            ("@/ directory // file ", "@/ directory / file "),
            ("@/a/./b/../c", "@/a/c"),
            ("@/./a", "@/a"),
            ("@/a/.", "@/a"),
            ("@/a/b/..", "@/a"),
            ("@/a/../b", "@/b"),
            ("@/a/b/../../c", "@/c"),
        ],
    )
    def test_normalization(self, value: str, expected: str) -> None:
        normalized = normalize_project_path_id(value).unwrap()

        assert normalized == expected
        assert normalize_project_path_id(normalized).unwrap() == normalized

    @pytest.mark.parametrize(
        "value",
        [
            "",
            "@",
            "@file",
            "file",
            "./file",
            "/file",
            " @/file",
            "@/..",
            "@//",
            "@/a/",
            "@/a//",
            "@/a/../",
            "@/../a",
            "@//../a",
            "@/a/../../a",
        ],
    )
    def test_invalid_path(self, value: str) -> None:
        errors = normalize_project_path_id(value).unwrap_err()

        assert len(errors) == 1
        error = errors[0]
        assert isinstance(error, InvalidProjectPath)
        assert error.code == "invalid_project_path"
        assert error.path == value

    @pytest.mark.parametrize(
        "value",
        [
            "@/Case/FILE",
            "@/café/資料",
            "@/ directory / file ",
            "@/a/.../b",
            "@/~/file",
            "@/a\\b/file",
            "@/name:section",
            "@/src/{**package_path}/*.[pP][yY]",
        ],
    )
    def test_preserves_segment_text(self, value: str) -> None:
        assert normalize_project_path_id(value).unwrap() == value

    def test_structured_error(self) -> None:
        error = normalize_project_path_id("@/../file ").unwrap_err()[0]

        assert error.as_record() == {
            "type": "error",
            "code": "invalid_project_path",
            "message": error.format_message(),
            "path": "@/../file ",
        }
