from pathlib import Path

import pytest
from pytest_mock import MockerFixture

from llm_tool_cli.paths import FileGlobPattern, ProjectPathId
from llm_tool_cli.paths.errors import InvalidGlobPattern, InvalidProjectPath


class TestFileGlobPattern:
    @pytest.mark.parametrize(
        "pattern",
        ["{*bad-name}", "{**}", "{***name}", "{*unclosed", "{*x}/{**x}", "@/src/{*1module}.py"],
    )
    def test_parse__invalid_capture_diagnostics(self, pattern: str) -> None:
        [failure] = FileGlobPattern.parse(pattern).unwrap_err()

        assert isinstance(failure, InvalidGlobPattern)
        assert failure.pattern == pattern
        assert failure.reason

    def test_parse__keeps_text_and_extracts_captures_without_resolution(self, mocker: MockerFixture) -> None:
        resolve = mocker.patch.object(Path, "resolve")
        text = "{base}/{**package}/{*module}.py"

        pattern = FileGlobPattern.parse(text).unwrap()

        assert pattern.text == text
        assert pattern.capture_names == {"package", "module"}
        assert FileGlobPattern.parse("{[*]literal}.py").unwrap().capture_names == set()
        assert FileGlobPattern.parse("[{*literal}].py").unwrap().capture_names == set()
        assert FileGlobPattern.parse("").unwrap().capture_names == set()
        resolve.assert_not_called()

    @pytest.mark.parametrize("pattern", ["@/", "@/.", "@/a/..", ".", "nested/.."])
    def test_normalize__root_pattern(self, pattern: str) -> None:
        normalized = FileGlobPattern.parse(pattern).unwrap().normalize().unwrap()

        assert normalized.text == "@/"

    def test_normalize__preserves_captures_in_retained_components(self) -> None:
        pattern = FileGlobPattern.parse("nested/../src/{*discard}/../{**package}/{*module}.py").unwrap()

        normalized = pattern.normalize().unwrap()

        assert normalized.text == "@/src/{**package}/{*module}.py"
        assert normalized.capture_names == {"package", "module"}

    @pytest.mark.parametrize("pattern", ["", "../*", "@/../*", "@/a/", "/project/*.py", "~/src/*.py"])
    def test_normalize__invalid_path(self, pattern: str) -> None:
        [failure] = FileGlobPattern.parse(pattern).unwrap().normalize().unwrap_err()

        assert isinstance(failure, InvalidProjectPath)
        assert failure.path == pattern

    def test_matcher__compares_normalized_membership_without_capture_names(self) -> None:
        captured = FileGlobPattern.parse("src/{**package}/{*module}.py").unwrap().normalize().unwrap()
        plain = FileGlobPattern.parse("@/src/**/*.py").unwrap().normalize().unwrap()
        renamed = FileGlobPattern.parse("@/src/{**directory}/{*name}.py").unwrap().normalize().unwrap()

        matcher = captured.matcher(include_captures=False)

        assert matcher == plain.matcher(include_captures=False)
        assert matcher == renamed.matcher(include_captures=False)
        assert captured.match(ProjectPathId("@/src/api.py")).unwrap() == {"package": "", "module": "api"}

    @pytest.mark.parametrize(
        ("first", "second"),
        [
            ("@/src/{*left}{*right}.py", "@/src/**.py"),
            ("@/src/[{*literal}].py", "@/src/[*].py"),
        ],
    )
    def test_matcher__preserves_wildcard_boundaries_and_bracket_classes(self, first: str, second: str) -> None:
        first_matcher = FileGlobPattern.parse(first).unwrap().matcher(include_captures=False)
        second_matcher = FileGlobPattern.parse(second).unwrap().matcher(include_captures=False)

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
        glob_pattern = FileGlobPattern.parse(pattern).unwrap()

        assert glob_pattern.match(ProjectPathId("@/" + matching)).unwrap() == {}
        assert glob_pattern.match(ProjectPathId("@/" + nonmatching)).unwrap() is None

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
        assert FileGlobPattern.parse(pattern).unwrap().match(ProjectPathId(path)).unwrap() == expected

    def test_match__reports_rejected_pattern(self) -> None:
        pattern = FileGlobPattern.parse("../*.py").unwrap()

        assert pattern.match(ProjectPathId("@/file.py")).is_err(InvalidProjectPath)

    def test_match__treats_a_symlink_prefix_as_text(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
    ) -> None:
        (tmp_path / "link").symlink_to(tmp_path)
        monkeypatch.chdir(tmp_path)
        resolve = mocker.spy(Path, "resolve")
        lstat = mocker.spy(Path, "lstat")

        pattern = FileGlobPattern.parse("link/{*module}.py").unwrap()

        assert pattern.normalize().unwrap().text == "@/link/{*module}.py"
        assert pattern.match(ProjectPathId("@/link/api.py")).unwrap() == {"module": "api"}
        resolve.assert_not_called()
        lstat.assert_not_called()
