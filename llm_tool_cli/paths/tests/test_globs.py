from pathlib import Path

import pytest
from pytest_mock import MockerFixture

from llm_tool_cli.paths import FileGlobPattern, ProjectGlobPattern, ProjectPathId
from llm_tool_cli.paths.errors import InvalidGlobPattern, InvalidProjectPath


class TestBaseGlobPattern:
    @pytest.mark.parametrize("pattern_type", [FileGlobPattern, ProjectGlobPattern])
    @pytest.mark.parametrize(
        "pattern",
        [
            "{*bad-name}",
            "{**}",
            "{***name}",
            "{*unclosed",
            "{*x}/{**x}",
            "@/src/{*1module}.py",
            "src/./{*bad-name}.py",
        ],
    )
    def test_parse__invalid_capture_diagnostics(
        self, pattern_type: type[FileGlobPattern] | type[ProjectGlobPattern], pattern: str
    ) -> None:
        [failure] = pattern_type.parse(pattern).unwrap_err()

        assert isinstance(failure, InvalidGlobPattern)
        assert failure.pattern == pattern
        assert failure.reason

    @pytest.mark.parametrize("pattern_type", [FileGlobPattern, ProjectGlobPattern])
    def test_capture_names__ignores_templates_and_bracket_contents(
        self, pattern_type: type[FileGlobPattern] | type[ProjectGlobPattern], mocker: MockerFixture
    ) -> None:
        resolve = mocker.patch.object(Path, "resolve")
        text = "@/{base}/{**package}/{*module}.py"

        pattern = pattern_type.parse(text).unwrap()

        assert pattern.text == text
        assert pattern.capture_names == {"package", "module"}
        assert pattern_type.parse("{[*]literal}.py").unwrap().capture_names == set()
        assert pattern_type.parse("[{*literal}].py").unwrap().capture_names == set()
        resolve.assert_not_called()

    def test_eq__distinguishes_pattern_types_with_the_same_text(self) -> None:
        ordinary = FileGlobPattern.parse("@/src/*.py").unwrap()
        project = ProjectGlobPattern.parse("@/src/*.py").unwrap()

        assert ordinary.text == project.text
        assert len({ordinary, project}) == 2


class TestFileGlobPattern:
    @pytest.mark.parametrize(
        ("text", "normalized"),
        [
            ("src//old/../{*module}.py/", "src/{*module}.py"),
            ("/old/../**/{*module}.py", "/**/{*module}.py"),
            (".././{*module}.py", "../{*module}.py"),
            ("//src/{*discard}/../{*module}.py", "//src/{*module}.py"),
        ],
    )
    def test_normalize__uses_posix_path_rules(self, text: str, normalized: str) -> None:
        pattern = FileGlobPattern.parse(text).unwrap()

        normalized_pattern = pattern.normalize()

        assert pattern.text == text
        assert normalized_pattern.text == normalized
        assert normalized_pattern.capture_names == {"module"}

    @pytest.mark.parametrize(
        ("text", "matching", "nonmatching"),
        [
            ("src/{*module}.py", "src/api.py", "/src/api.py"),
            ("@/src/{*module}.py", "@/src/api.py", "src/api.py"),
            ("~/src/{*module}.py", "~/src/api.py", "src/api.py"),
        ],
    )
    def test_match__compares_literal_path_text(self, text: str, matching: str, nonmatching: str) -> None:
        pattern = FileGlobPattern.parse(text).unwrap()

        assert pattern.match(matching) == {"module": "api"}
        assert pattern.match(nonmatching) is None

    def test_match__absolute_recursive_capture_preserves_the_root_separator(self) -> None:
        pattern = FileGlobPattern.parse("/{**package}/{*module}.py").unwrap()

        assert pattern.match("/api.py") == {"package": "", "module": "api"}
        assert pattern.match("/core/nested/api.py") == {"package": "core/nested", "module": "api"}
        assert pattern.match("api.py") is None

    def test_match__preserves_repeated_and_trailing_separators(self) -> None:
        pattern = FileGlobPattern.parse("/src//*.py/").unwrap()

        assert pattern.match("/src//api.py/") == {}
        assert pattern.match("/src/api.py/") is None
        assert pattern.match("/src//api.py") is None


class TestProjectGlobPattern:
    @pytest.mark.parametrize("pattern", ["@/", "@/.", "@/a/..", ".", "nested/.."])
    def test_parse__normalizes_root_pattern(self, pattern: str) -> None:
        normalized = ProjectGlobPattern.parse(pattern).unwrap()

        assert normalized.text == "@/"

    @pytest.mark.parametrize("discarded", ["{*discard}", "{*bad-name}"])
    def test_parse__normalizes_before_validating_retained_components(self, discarded: str) -> None:
        normalized = ProjectGlobPattern.parse(f"nested/../src/{discarded}/../{{**package}}/{{*module}}.py").unwrap()

        assert normalized.text == "@/src/{**package}/{*module}.py"
        assert normalized.capture_names == {"package", "module"}

    @pytest.mark.parametrize("pattern", ["", "../*", "@/../*", "@/a/", "/project/*.py", "~/src/*.py"])
    def test_parse__invalid_path(self, pattern: str) -> None:
        [failure] = ProjectGlobPattern.parse(pattern).unwrap_err()

        assert isinstance(failure, InvalidProjectPath)
        assert failure.path == pattern

    def test_matcher__compares_normalized_membership_without_capture_names(self) -> None:
        captured = ProjectGlobPattern.parse("src/{**package}/{*module}.py").unwrap()
        plain = ProjectGlobPattern.parse("@/src/**/*.py").unwrap()
        renamed = ProjectGlobPattern.parse("@/src/{**directory}/{*name}.py").unwrap()

        matcher = captured.matcher(include_captures=False)

        assert matcher == plain.matcher(include_captures=False)
        assert matcher == renamed.matcher(include_captures=False)
        assert captured.match(ProjectPathId("@/src/api.py")) == {"package": "", "module": "api"}

    @pytest.mark.parametrize(
        ("first", "second"),
        [
            ("@/src/{*left}{*right}.py", "@/src/**.py"),
            ("@/src/[{*literal}].py", "@/src/[*].py"),
        ],
    )
    def test_matcher__preserves_wildcard_boundaries_and_bracket_classes(self, first: str, second: str) -> None:
        first_matcher = ProjectGlobPattern.parse(first).unwrap().matcher(include_captures=False)
        second_matcher = ProjectGlobPattern.parse(second).unwrap().matcher(include_captures=False)

        assert first_matcher != second_matcher

    @pytest.mark.parametrize(
        ("pattern", "matching", "nonmatching"),
        [
            ("*.py", "a.py", "dir/a.py"),
            ("a?.py", "a1.py", "a/1.py"),
            ("[ab].py", "a.py", "c.py"),
            ("[!a].py", "b.py", "a.py"),
            ("[a-z].py", "b.py", "B.py"),
            ("star[*].py", "star*.py", "starfile.py"),
            ("[[]file].py", "[file].py", "file.py"),
            ("[]].py", "].py", "a.py"),
            ("[**].py", "*.py", "dir/a.py"),
            ("[{*literal}].py", "e.py", "example.py"),
            ("[abc", "[abc", "a"),
            ("[a/b]", "[a/b]", "a"),
            ("**/*.py", "a.py", "a.txt"),
            ("a**.py", "a/deep/line\nbreak.py", "b.py"),
            ("a**/b.py", "ab.py", "dir/ab.py"),
            ("{variable}", "{variable}", "value"),
            ("a\\b", "a\\b", "a/b"),
        ],
    )
    def test_match__wildcard_semantics(self, pattern: str, matching: str, nonmatching: str) -> None:
        glob_pattern = ProjectGlobPattern.parse(pattern).unwrap()

        assert glob_pattern.match(ProjectPathId("@/" + matching)) == {}
        assert glob_pattern.match(ProjectPathId("@/" + nonmatching)) is None

    @pytest.mark.parametrize(
        ("pattern", "path", "expected"),
        [
            ("@/", "@/", {}),
            ("@/.", "@/", {}),
            ("@/a/..", "@/", {}),
            (".", "@/", {}),
            ("@/", "@/file", None),
            ("src/{**package}/{*module}.py", "@/src/core/api.py", {"package": "core", "module": "api"}),
            ("src/{**package}/{*module}.py", "@/src/api.py", {"package": "", "module": "api"}),
            ("@//src//{**package}//{*module}.py", "@/src/core/api.py", {"package": "core", "module": "api"}),
            ("@/src//{**package}//{*module}.py", "@/src/api.py", {"package": "", "module": "api"}),
            ("src/{**module_path}.py", "@/src/core/api.py", {"module_path": "core/api"}),
            ("src/{**module_path}.py", "@/src/api.py", {"module_path": "api"}),
            ("src/{*module}.py", "@/src/core/api.py", None),
            ("src/{*module}.py", "@/src/.py", {"module": ""}),
            ("src/{**package}/{*module}.py", "@/src/one/two/api.py", {"package": "one/two", "module": "api"}),
            ("src/*.py", "@/src/file.py", {}),
            ("src/**", "@/src", None),
            ("src/{*left}{*right}.py", "@/src/name.py", {"left": "name", "right": ""}),
            ("src/{*left}{*right}.py", "@/src/nested/name.py", None),
        ],
    )
    def test_match__accepts_missing_references(self, pattern: str, path: str, expected: dict[str, str] | None) -> None:
        assert ProjectGlobPattern.parse(pattern).unwrap().match(ProjectPathId(path)) == expected

    def test_match__treats_a_symlink_prefix_as_text(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
    ) -> None:
        (tmp_path / "link").symlink_to(tmp_path)
        monkeypatch.chdir(tmp_path)
        resolve = mocker.spy(Path, "resolve")
        lstat = mocker.spy(Path, "lstat")

        pattern = ProjectGlobPattern.parse("link/{*module}.py").unwrap()

        assert pattern.text == "@/link/{*module}.py"
        assert pattern.match(ProjectPathId("@/link/api.py")) == {"module": "api"}
        resolve.assert_not_called()
        lstat.assert_not_called()
