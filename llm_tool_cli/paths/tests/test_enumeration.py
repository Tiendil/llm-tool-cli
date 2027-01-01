import glob
from collections.abc import Iterator
from os import stat_result
from pathlib import Path

import pytest
from pytest_mock import MockerFixture

from llm_tool_cli.paths import (
    ProjectGlobPattern,
    ProjectPathId,
    ProjectRootPath,
    enumerate_project_files,
    globs,
    resolve_project_root,
)
from llm_tool_cli.paths.errors import FilesUnreadable


class TestTarget:
    @pytest.mark.parametrize("target", ["missing", "broken"])
    @pytest.mark.parametrize("text", ["broken", "broken/*.py", "broken/**/*", "*"])
    def test_skips_dangling_and_looping_links(self, tmp_path: Path, text: str, target: str) -> None:
        (tmp_path / "broken").symlink_to(tmp_path / target)
        pattern = ProjectGlobPattern.parse(text).unwrap()

        assert enumerate_project_files(ProjectRootPath(tmp_path), pattern).unwrap() == []

    @pytest.mark.parametrize("text", ["src/*.py", "**/*.py"])
    def test_inspection_failure_retains_cause(self, tmp_path: Path, mocker: MockerFixture, text: str) -> None:
        prefix = tmp_path / "src"
        prefix.mkdir()
        cause = PermissionError("cannot inspect directory")
        stat = Path.stat

        def inspect_path(path: Path) -> stat_result:
            if path == prefix:
                raise cause
            return stat(path)

        mocker.patch.object(Path, "stat", autospec=True, side_effect=inspect_path)

        pattern = ProjectGlobPattern.parse(text).unwrap()

        [failure] = enumerate_project_files(ProjectRootPath(tmp_path), pattern).unwrap_err()

        assert isinstance(failure, FilesUnreadable)
        assert failure.path == str(tmp_path)
        assert failure.cause == cause


class TestEnumerateProjectFiles:
    def test_failed_enumeration_does_not_report_partial_cycles(self, tmp_path: Path, mocker: MockerFixture) -> None:
        cycle = tmp_path / "alias"
        cycle.symlink_to(tmp_path)
        cycles: list[ProjectPathId] = []
        pattern = ProjectGlobPattern.parse("**/*.py").unwrap()

        def entries() -> Iterator[Path]:
            yield cycle
            raise PermissionError("cannot finish listing")

        mocker.patch.object(Path, "iterdir", side_effect=entries)

        result = enumerate_project_files(ProjectRootPath(tmp_path), pattern, on_cycle=cycles.append)

        assert result.is_err(FilesUnreadable)
        assert cycles == []

    def test_reuses_resolved_root_and_parsed_pattern_across_scans(self, tmp_path: Path, mocker: MockerFixture) -> None:
        root = resolve_project_root(tmp_path).unwrap()
        pattern = ProjectGlobPattern.parse("src/../{*module}.py").unwrap()
        resolve = mocker.spy(Path, "resolve")
        parse = mocker.spy(globs, "_parse_parts")

        assert enumerate_project_files(root, pattern).unwrap() == []
        (root / "api.py").touch()
        assert enumerate_project_files(root, pattern).unwrap() == ["@/api.py"]
        assert pattern.match(ProjectPathId("@/api.py")) == {"module": "api"}
        resolve.assert_not_called()
        parse.assert_not_called()

    def test_recursive_patterns_dedicated_components(self, tmp_path: Path) -> None:
        (tmp_path / "nested").mkdir()
        (tmp_path / "nested/a.py").touch()
        (tmp_path / "b.py").touch()
        (tmp_path / "broken.py").symlink_to(tmp_path / "absent")

        pattern = ProjectGlobPattern.parse("**/*.py").unwrap()

        assert enumerate_project_files(ProjectRootPath(tmp_path), pattern).unwrap() == ["@/b.py", "@/nested/a.py"]

    @pytest.mark.parametrize("prefix", ["missing", "file/child", "file"])
    def test_missing_or_non_directory_prefix_has_no_matches(self, tmp_path: Path, prefix: str) -> None:
        (tmp_path / "file").touch()

        pattern = ProjectGlobPattern.parse(prefix + "/*").unwrap()

        assert enumerate_project_files(ProjectRootPath(tmp_path), pattern).unwrap() == []

    @pytest.mark.parametrize(
        "text",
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
    def test_enumeration_and_matching_share_the_same_grammar(self, tmp_path: Path, text: str) -> None:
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
        pattern = ProjectGlobPattern.parse(text).unwrap()
        expected = [
            "@/" + name
            for name in sorted(names, key=lambda name: Path(name).parts)
            if pattern.match(ProjectPathId("@/" + name)) is not None
        ]

        assert enumerate_project_files(ProjectRootPath(tmp_path), pattern).unwrap() == expected

    def test_recursive_captures_and_embedded_wildcards_select_nested_files(self, tmp_path: Path) -> None:
        (tmp_path / "a").mkdir()
        (tmp_path / "a/nested.py").touch()
        (tmp_path / "a.py").touch()

        for text in ["a**.py", "{**module}.py"]:
            pattern = ProjectGlobPattern.parse(text).unwrap()
            assert enumerate_project_files(ProjectRootPath(tmp_path), pattern).unwrap() == ["@/a/nested.py", "@/a.py"]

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

        pattern = ProjectGlobPattern.parse("s?c/**/*.py").unwrap()

        assert enumerate_project_files(ProjectRootPath(tmp_path), pattern).unwrap() == ["@/src/file.py"]


class TestWalkFiles:
    def test_skips_cycles_named_like_wildcards(self, tmp_path: Path) -> None:
        (tmp_path / "ordinary").touch()
        (tmp_path / "*").symlink_to(tmp_path)
        (tmp_path / "**").symlink_to(tmp_path)

        pattern = ProjectGlobPattern.parse("**/*").unwrap()

        assert enumerate_project_files(ProjectRootPath(tmp_path), pattern).unwrap() == ["@/ordinary"]

    @pytest.mark.parametrize("text", ["**/*", "@/**/*", "**", "**/**"])
    def test_unique_files_in_component_order_including_hidden_entries(self, tmp_path: Path, text: str) -> None:
        names = ["a/child", "a.txt", ".hidden/file", ".hidden-file", "z"]
        for name in names:
            path = tmp_path / name
            path.parent.mkdir(exist_ok=True)
            path.touch()
        (tmp_path / "empty").mkdir()

        pattern = ProjectGlobPattern.parse(text).unwrap()

        assert enumerate_project_files(ProjectRootPath(tmp_path), pattern).unwrap() == [
            "@/.hidden/file",
            "@/.hidden-file",
            "@/a/child",
            "@/a.txt",
            "@/z",
        ]

    @pytest.mark.parametrize("text", ["**/*.py", "@/**/*.py", "@//**//*.py", "**/a?.[pt][xy]", "**/[!b]*.py"])
    def test_glob_syntax_and_zero_directory_recursion(self, tmp_path: Path, text: str) -> None:
        (tmp_path / "nested").mkdir()
        for name in ["a1.py", "nested/a2.py", "b.txt"]:
            (tmp_path / name).touch()

        pattern = ProjectGlobPattern.parse(text).unwrap()

        assert enumerate_project_files(ProjectRootPath(tmp_path), pattern).unwrap() == ["@/a1.py", "@/nested/a2.py"]

    @pytest.mark.parametrize("text", ["**/*", "**", "**/*.py"])
    def test_preserves_each_alias_and_skips_cycles(self, tmp_path: Path, text: str) -> None:
        project = ProjectRootPath(tmp_path / "project")
        project.mkdir()
        target = tmp_path / "outside"
        target.mkdir()
        (target / "outside.py").touch()
        (target / "back").symlink_to(project)
        (project / "ordinary.py").touch()
        for name, destination in [
            ("file.py", project / "ordinary.py"),
            ("external.py", target / "outside.py"),
            ("directory", target),
            ("second", target),
            ("cycle", project),
            ("loop.py", project / "loop.py"),
            ("broken.py", project / "missing"),
        ]:
            (project / name).symlink_to(destination)

        pattern = ProjectGlobPattern.parse(text).unwrap()

        cycles: list[ProjectPathId] = []
        assert enumerate_project_files(project, pattern, on_cycle=cycles.append).unwrap() == [
            "@/directory/outside.py",
            "@/external.py",
            "@/file.py",
            "@/ordinary.py",
            "@/second/outside.py",
        ]
        assert sorted(cycles) == ["@/cycle", "@/directory/back", "@/second/back"]


class TestGlobFiles:
    def test_follows_symlink_below_a_wildcard_selected_directory(self, tmp_path: Path) -> None:
        root = ProjectRootPath(tmp_path / "project")
        (root / "nested").mkdir(parents=True)
        (tmp_path / "outside.py").touch()
        (root / "nested/link").symlink_to(tmp_path)

        pattern = ProjectGlobPattern.parse("*/link/*.py").unwrap()

        assert enumerate_project_files(root, pattern).unwrap() == ["@/nested/link/outside.py"]

    @pytest.mark.parametrize("text", ["link.py", "*.py", "link[/*.py", "link[/**/*.py", "@/link[/link.py"])
    def test_follows_file_and_directory_links_with_literal_and_wildcard_patterns(
        self, tmp_path: Path, text: str
    ) -> None:
        root = ProjectRootPath(tmp_path / "project")
        root.mkdir()
        (tmp_path / "target").touch()
        (root / "link.py").symlink_to(tmp_path / "target")
        (root / "link[").symlink_to(root)
        pattern = ProjectGlobPattern.parse(text).unwrap()
        expected = "@/link[/link.py" if "link[" in text else "@/link.py"

        assert enumerate_project_files(root, pattern).unwrap() == [expected]

    def test_ignores_symlinks_removed_by_glob_normalization(self, tmp_path: Path, mocker: MockerFixture) -> None:
        root = ProjectRootPath(tmp_path / "project")
        root.mkdir()
        (root / "inside.py").touch()
        outside = tmp_path / "outside"
        outside.mkdir()
        (tmp_path / "outside.py").touch()
        link = root / "link"
        link.symlink_to(outside)
        inspect = mocker.spy(Path, "stat")

        pattern = ProjectGlobPattern.parse("link/../*.py").unwrap()

        assert enumerate_project_files(root, pattern).unwrap() == ["@/inside.py"]
        assert link not in [call.args[0] for call in inspect.call_args_list]

    def test_missing_directory_or_file_root_produces_no_files(self, tmp_path: Path) -> None:
        (tmp_path / "file").touch()
        pattern = ProjectGlobPattern.parse("**/*").unwrap()

        assert enumerate_project_files(ProjectRootPath(tmp_path / "missing"), pattern).unwrap() == []
        assert enumerate_project_files(ProjectRootPath(tmp_path / "file"), pattern).unwrap() == []

    def test_literal_pattern_and_escaped_metacharacters(self, tmp_path: Path) -> None:
        directory = tmp_path / "[work]*?"
        directory.mkdir()
        (directory / "file.py").touch()

        pattern = ProjectGlobPattern.parse(glob.escape(directory.name) + "/file.py").unwrap()

        assert enumerate_project_files(ProjectRootPath(tmp_path), pattern).unwrap() == ["@/[work]*?/file.py"]

    @pytest.mark.parametrize("directory", ["[project]*?", "{*module}", "{*unclosed"])
    def test_treats_root_name_as_literal(self, tmp_path: Path, directory: str) -> None:
        root = ProjectRootPath(tmp_path / directory)
        (root / "src").mkdir(parents=True)
        (root / "src/api.py").touch()
        pattern = ProjectGlobPattern.parse("src/{*module}.py").unwrap()

        assert enumerate_project_files(root, pattern).unwrap() == ["@/src/api.py"]

    def test_uses_a_root_resolved_through_a_symlink(self, tmp_path: Path) -> None:
        root = tmp_path / "project"
        root.mkdir()
        (root / "file.py").touch()
        alias = tmp_path / "alias"
        alias.symlink_to(root)
        resolved = resolve_project_root(alias).unwrap()
        pattern = ProjectGlobPattern.parse("*.py").unwrap()

        assert enumerate_project_files(resolved, pattern).unwrap() == ["@/file.py"]

    @pytest.mark.parametrize("text", ["alias/*.py", "@/*/*.py", "alias/**/*.py", "*/**/*.py"])
    def test_bounded_prefix_can_revisit_the_root_before_recursion(self, tmp_path: Path, text: str) -> None:
        root = tmp_path / "project"
        root.mkdir()
        (root / "file.py").touch()
        alias = root / "alias"
        alias.symlink_to(root)
        resolved = resolve_project_root(alias).unwrap()
        pattern = ProjectGlobPattern.parse(text).unwrap()

        cycles: list[ProjectPathId] = []
        assert enumerate_project_files(resolved, pattern, on_cycle=cycles.append).unwrap() == ["@/alias/file.py"]
        assert cycles == (["@/alias/alias"] if "**" in text else [])

    @pytest.mark.parametrize("text", ["@/", "@/.", "@/a/..", ".", "nested/.."])
    def test_root_directory_pattern_does_not_select_files(self, tmp_path: Path, text: str) -> None:
        (tmp_path / "file.py").touch()
        nested = tmp_path / "nested"
        nested.mkdir()
        (nested / "other.py").touch()
        pattern = ProjectGlobPattern.parse(text).unwrap()

        assert enumerate_project_files(ProjectRootPath(tmp_path), pattern).unwrap() == []

    def test_directory_read_failure_is_not_an_empty_result(self, tmp_path: Path, mocker: MockerFixture) -> None:
        cause = PermissionError("cannot list directory")
        mocker.patch.object(Path, "iterdir", side_effect=cause)

        pattern = ProjectGlobPattern.parse("**/*").unwrap()

        failure = enumerate_project_files(ProjectRootPath(tmp_path), pattern).unwrap_err()[0]

        assert isinstance(failure, FilesUnreadable)
        assert failure.code == "files_unreadable"
        assert failure.path == str(tmp_path)
        assert failure.cause == cause
        assert "cause" not in failure.as_record()

    def test_unexpected_failure_remains_an_exception(self, tmp_path: Path, mocker: MockerFixture) -> None:
        mocker.patch.object(Path, "iterdir", side_effect=ValueError("unexpected failure"))
        pattern = ProjectGlobPattern.parse("**/*").unwrap()

        with pytest.raises(ValueError, match="unexpected failure"):
            enumerate_project_files(ProjectRootPath(tmp_path), pattern)
