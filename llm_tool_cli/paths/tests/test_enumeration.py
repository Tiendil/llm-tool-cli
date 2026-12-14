import glob
from collections.abc import Iterator
from os import stat_result
from pathlib import Path

import pytest
from pytest_mock import MockerFixture

from llm_tool_cli.paths import FileGlobPattern, ProjectPathId, enumerate_files
from llm_tool_cli.paths.enumeration import _walk_files
from llm_tool_cli.paths.errors import FilesUnreadable, InvalidGlobPattern, InvalidProjectPath, PathResolutionFailed


class TestWalkFiles:
    def test_only_regular_files_without_following_links(self, tmp_path: Path) -> None:
        (tmp_path / "nested").mkdir()
        (tmp_path / "nested/file").touch()
        (tmp_path / "cycle").symlink_to(tmp_path)
        (tmp_path / "link").symlink_to(tmp_path / "nested/file")
        (tmp_path / "broken").symlink_to(tmp_path / "missing")

        assert list(_walk_files(tmp_path)) == [tmp_path / "nested/file"]
        assert list(_walk_files(tmp_path / "missing")) == []
        assert list(_walk_files(tmp_path / "nested/file/child")) == []


class TestEnumerateFiles:
    def test_recursive_patterns_dedicated_components(self, tmp_path: Path) -> None:
        (tmp_path / "nested").mkdir()
        (tmp_path / "nested/a.py").touch()
        (tmp_path / "b.py").touch()
        (tmp_path / "broken.py").symlink_to(tmp_path / "absent")

        assert enumerate_files(tmp_path, "**/*.py").unwrap() == ["@/b.py", "@/nested/a.py"]

    @pytest.mark.parametrize("prefix", ["missing", "file/child", "file"])
    def test_missing_or_non_directory_prefix_has_no_matches(self, tmp_path: Path, prefix: str) -> None:
        (tmp_path / "file").touch()

        assert enumerate_files(tmp_path, prefix + "/*").unwrap() == []

    @pytest.mark.parametrize(
        "pattern",
        [
            "**/*",
            "**",
            "**/**",
            "src/[ab].py",
            "src/[!b]*.py",
            "src/a**.py",
            "src/{*module}.py",
            "src/{**module}.py",
            "{**directory}/{*file}",
            "src/star[*].py",
            "src/**/a?.py",
            "src/[[]literal].py",
            "src/a.py/**",
            "src/[**].py",
            "src/[a/nested].py",
            "src/Case.py",
            "src/[!x]*.py",
        ],
    )
    def test_enumeration_and_matching_share_the_same_grammar(self, tmp_path: Path, pattern: str) -> None:
        names = [
            "src/a.py",
            "src/b.py",
            "src/a/nested.py",
            "src/.hidden/a1.py",
            "src/.hidden.py",
            "src/star*.py",
            "src/[literal].py",
            "src/line\nbreak.py",
            "src/*.py",
            "src/case.py",
            "docs/a.py",
            "root.txt",
        ]
        for name in names:
            path = tmp_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        pattern_value = FileGlobPattern.parse(pattern).unwrap()
        expected = [
            "@/" + name
            for name in sorted(names, key=lambda name: Path(name).parts)
            if pattern_value.match(ProjectPathId("@/" + name)).unwrap() is not None
        ]

        assert enumerate_files(tmp_path, pattern).unwrap() == expected

    def test_recursive_captures_and_embedded_wildcards_select_nested_files(self, tmp_path: Path) -> None:
        (tmp_path / "a").mkdir()
        (tmp_path / "a/nested.py").touch()
        (tmp_path / "a.py").touch()

        for pattern in ["a**.py", "{**module}.py"]:
            assert enumerate_files(tmp_path, pattern).unwrap() == ["@/a/nested.py", "@/a.py"]

    def test_nonmatching_directories_are_not_traversed(self, tmp_path: Path, mocker: MockerFixture) -> None:
        (tmp_path / "src").mkdir()
        (tmp_path / "src/file.py").touch()
        (tmp_path / "unrelated").mkdir()
        iterdir = Path.iterdir

        def read_directory(path: Path) -> Iterator[Path]:
            if path == tmp_path / "unrelated":
                raise PermissionError("must not traverse unrelated directory")
            return iterdir(path)

        mocker.patch.object(Path, "iterdir", autospec=True, side_effect=read_directory)

        assert enumerate_files(tmp_path, "s?c/**/*.py").unwrap() == ["@/src/file.py"]

    def test_wildcards_do_not_resolve_literal_symlink_names(self, tmp_path: Path) -> None:
        (tmp_path / "ordinary").touch()
        (tmp_path / "*").symlink_to(tmp_path)
        (tmp_path / "**").symlink_to(tmp_path)

        assert enumerate_files(tmp_path).unwrap() == ["@/ordinary"]

    @pytest.mark.parametrize("pattern", ["**/*", "@/**/*", "**", "**/**"])
    def test_unique_files_in_component_order_including_hidden_entries(self, tmp_path: Path, pattern: str) -> None:
        names = ["a/child", "a.txt", ".hidden/file", ".hidden-file", "z"]
        for name in names:
            path = tmp_path / name
            path.parent.mkdir(exist_ok=True)
            path.touch()
        (tmp_path / "empty").mkdir()

        assert enumerate_files(tmp_path, pattern).unwrap() == [
            "@/.hidden/file",
            "@/.hidden-file",
            "@/a/child",
            "@/a.txt",
            "@/z",
        ]

    @pytest.mark.parametrize("pattern", ["**/*.py", "@/**/*.py", "@//**//*.py", "**/a?.[pt][xy]", "**/[!b]*.py"])
    def test_glob_syntax_and_zero_directory_recursion(self, tmp_path: Path, pattern: str) -> None:
        (tmp_path / "nested").mkdir()
        for name in ["a1.py", "nested/a2.py", "b.txt"]:
            (tmp_path / name).touch()

        assert enumerate_files(tmp_path, pattern).unwrap() == ["@/a1.py", "@/nested/a2.py"]

    @pytest.mark.parametrize("pattern", ["**/*", "**", "*.py", "*/**/*"])
    def test_skips_all_discovered_links(self, tmp_path: Path, pattern: str) -> None:
        project = tmp_path / "project"
        project.mkdir()
        target = tmp_path / "outside"
        target.mkdir()
        (target / "outside.py").touch()
        (project / "ordinary.py").touch()
        for name, destination in [
            ("file.py", project / "ordinary.py"),
            ("external.py", target / "outside.py"),
            ("directory", target),
            ("cycle", project),
            ("broken.py", project / "missing"),
        ]:
            (project / name).symlink_to(destination)

        expected = [] if pattern == "*/**/*" else ["@/ordinary.py"]
        assert enumerate_files(project, pattern).unwrap() == expected

    def test_skips_symlink_below_a_wildcard_selected_directory(self, tmp_path: Path) -> None:
        root = tmp_path / "project"
        (root / "nested").mkdir(parents=True)
        (tmp_path / "outside.py").touch()
        (root / "nested/link").symlink_to(tmp_path)

        assert enumerate_files(root, "*/link/*.py").unwrap() == []

    @pytest.mark.parametrize(
        ("name", "pattern"),
        [("link", "link"), ("link", "link/**/*"), ("link", "@/link/*.py"), ("link[", "link[/*.py")],
    )
    def test_rejects_explicit_symlink_prefix(self, tmp_path: Path, name: str, pattern: str) -> None:
        link = tmp_path / name
        link.symlink_to(tmp_path)

        [failure] = enumerate_files(tmp_path, pattern).unwrap_err()

        assert isinstance(failure, InvalidProjectPath)
        assert failure.path == str(link)

    def test_normalizes_before_inspecting_search_paths(self, tmp_path: Path, mocker: MockerFixture) -> None:
        root = tmp_path / "project"
        root.mkdir()
        (root / "inside.py").touch()
        outside = tmp_path / "outside"
        outside.mkdir()
        (tmp_path / "outside.py").touch()
        link = root / "link"
        link.symlink_to(outside)
        inspect = mocker.spy(Path, "lstat")

        assert enumerate_files(root, "link/../*.py").unwrap() == ["@/inside.py"]
        assert link not in [call.args[0] for call in inspect.call_args_list]

    def test_missing_directory_or_file_root_produces_no_files(self, tmp_path: Path) -> None:
        (tmp_path / "file").touch()

        assert enumerate_files(tmp_path, "missing/**/*").unwrap() == []
        assert enumerate_files(tmp_path / "missing").unwrap() == []
        assert enumerate_files(tmp_path / "file").unwrap() == []

    def test_literal_pattern_and_escaped_metacharacters(self, tmp_path: Path) -> None:
        directory = tmp_path / "[work]*?"
        directory.mkdir()
        (directory / "file.py").touch()

        pattern = glob.escape(directory.name) + "/file.py"

        assert enumerate_files(tmp_path, pattern).unwrap() == ["@/[work]*?/file.py"]

    def test_absolute_and_home_patterns(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("HOME", str(tmp_path))
        (tmp_path / "file.py").touch()

        assert enumerate_files(tmp_path, str(tmp_path / "*.py")).unwrap() == ["@/file.py"]
        assert enumerate_files(tmp_path, "~/*.py").unwrap() == ["@/file.py"]

    @pytest.mark.parametrize("directory", ["[project]*?", "{*module}", "{*unclosed"])
    def test_absolute_glob_treats_root_name_as_literal(self, tmp_path: Path, directory: str) -> None:
        root = tmp_path / directory
        (root / "src").mkdir(parents=True)
        (root / "src/api.py").touch()

        assert enumerate_files(root, str(root / "src/{*module}.py")).unwrap() == ["@/src/api.py"]

    @pytest.mark.parametrize("alias_parent", [".", "project"])
    def test_absolute_glob_accepts_both_spellings_of_a_symlink_root(self, tmp_path: Path, alias_parent: str) -> None:
        root = tmp_path / "project"
        root.mkdir()
        (root / "file.py").touch()
        alias = tmp_path / alias_parent / "alias"
        alias.symlink_to(root)

        for root_spelling in [alias, root]:
            assert enumerate_files(alias, str(root_spelling / "*.py")).unwrap() == ["@/file.py"]

    @pytest.mark.parametrize("pattern", ["alias/*.py", "@/alias/*.py"])
    def test_root_relative_glob_rejects_a_link_used_to_select_the_root(self, tmp_path: Path, pattern: str) -> None:
        root = tmp_path / "project"
        root.mkdir()
        alias = root / "alias"
        alias.symlink_to(root)

        [failure] = enumerate_files(alias, pattern).unwrap_err()

        assert isinstance(failure, InvalidProjectPath)
        assert failure.path == str(alias)

    def test_absolute_glob_rejects_an_unrelated_lexical_root_spelling(self, tmp_path: Path) -> None:
        root = tmp_path / "project"
        (root / "nested").mkdir(parents=True)
        (root / "file.py").touch()
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        alias = elsewhere / "alias"
        alias.symlink_to(root / "nested")
        supplied_root = alias / ".."
        outside_pattern = str(elsewhere / "*.py")

        assert enumerate_files(supplied_root, str(root / "*.py")).unwrap() == ["@/file.py"]
        [failure] = enumerate_files(supplied_root, outside_pattern).unwrap_err()

        assert isinstance(failure, InvalidProjectPath)
        assert failure.path == outside_pattern

    @pytest.mark.parametrize("pattern", ["@/", "@/.", "@/a/..", ".", "nested/.."])
    def test_root_directory_pattern_does_not_select_files(self, tmp_path: Path, pattern: str) -> None:
        (tmp_path / "file.py").touch()
        nested = tmp_path / "nested"
        nested.mkdir()
        (nested / "other.py").touch()

        assert enumerate_files(tmp_path, pattern).unwrap() == []

    @pytest.mark.parametrize("pattern", ["", "../*", "@/../*", "@/a/"])
    def test_invalid_patterns_preserve_diagnostics(self, tmp_path: Path, pattern: str) -> None:
        assert enumerate_files(tmp_path, pattern).is_err(InvalidProjectPath)

    @pytest.mark.parametrize("suffix", ["src/{*bad-name}.py", "src/{*module}/{**module}.py", "src/{*unclosed"])
    def test_invalid_glob_syntax_preserves_original_pattern(self, tmp_path: Path, suffix: str) -> None:
        pattern = str(tmp_path / suffix)

        [failure] = enumerate_files(tmp_path, pattern).unwrap_err()

        assert isinstance(failure, InvalidGlobPattern)
        assert failure.pattern == pattern
        assert failure.reason

    @pytest.mark.parametrize("pattern", ["@/../*", "{*bad-name}"])
    def test_root_resolution_failure_precedes_pattern_processing(self, tmp_path: Path, pattern: str) -> None:
        root = tmp_path / "loop"
        root.symlink_to(root)

        assert enumerate_files(root, pattern).is_err(PathResolutionFailed)

    def test_literal_prefix_inspection_failure_retains_cause(self, tmp_path: Path, mocker: MockerFixture) -> None:
        prefix = tmp_path / "src"
        prefix.mkdir()
        cause = PermissionError("cannot inspect directory")
        lstat = Path.lstat

        def inspect_path(path: Path) -> stat_result:
            if path == prefix:
                raise cause
            return lstat(path)

        mocker.patch.object(Path, "lstat", autospec=True, side_effect=inspect_path)

        [failure] = enumerate_files(tmp_path, "src/*.py").unwrap_err()

        assert isinstance(failure, FilesUnreadable)
        assert failure.path == str(tmp_path)
        assert failure.cause == cause

    def test_directory_read_failure_is_not_an_empty_result(self, tmp_path: Path, mocker: MockerFixture) -> None:
        cause = PermissionError("cannot list directory")
        mocker.patch.object(Path, "iterdir", side_effect=cause)

        failure = enumerate_files(tmp_path).unwrap_err()[0]

        assert isinstance(failure, FilesUnreadable)
        assert failure.code == "files_unreadable"
        assert failure.path == str(tmp_path)
        assert failure.cause == cause
        assert "cause" not in failure.as_record()

    def test_unexpected_failure_remains_an_exception(self, tmp_path: Path, mocker: MockerFixture) -> None:
        mocker.patch.object(Path, "iterdir", side_effect=ValueError("unexpected failure"))

        with pytest.raises(ValueError, match="unexpected failure"):
            enumerate_files(tmp_path)
