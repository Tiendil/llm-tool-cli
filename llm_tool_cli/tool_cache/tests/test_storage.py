from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest
import tomli
from filelock import FileLock, Timeout
from pytest_mock import MockerFixture

from llm_tool_cli.core.errors import ContextValueNotSet
from llm_tool_cli.file_locks import errors as lock_errors
from llm_tool_cli.file_locks.tests.helpers import held_lock
from llm_tool_cli.paths import CacheRootPath, PathSegment, ProjectRootPath, path_hash, resolve_project_root
from llm_tool_cli.tool_cache import errors
from llm_tool_cli.tool_cache.entities import CacheMarker
from llm_tool_cli.tool_cache.storage import _write_identity
from llm_tool_cli.tool_cache.tests.helpers import cached_entry, selected_project
from llm_tool_cli.tool_cache.tests.make import cache_storage


class TestWriteIdentity:
    @pytest.mark.parametrize("relative", ["global", "projects/" + "a" * 64])
    def test_writes_only_the_relative_entry_path(self, tmp_path: Path, relative: str) -> None:
        marker = CacheMarker(llm_tool_cli_cache=relative)
        path = tmp_path / "identity.toml"

        _write_identity(path, marker)

        values = tomli.loads(path.read_text(encoding="utf-8"))
        assert values == {"llm_tool_cli_cache": relative}
        assert CacheMarker.model_validate(values) == marker

    def test_refuses_to_replace_an_existing_marker(self, tmp_path: Path) -> None:
        path = tmp_path / "identity.toml"
        path.write_text("unrelated")

        with pytest.raises(FileExistsError):
            _write_identity(path, CacheMarker(llm_tool_cli_cache="global"))

        assert path.read_text() == "unrelated"


class TestToolCache:
    def test_global_entry__reuses_payload_without_creating_project_storage(self, tmp_path: Path) -> None:
        root = tmp_path / "cache"
        cache = cache_storage(root)
        assert not root.exists()

        entry = cache.global_entry().unwrap()
        assert entry == root / "global"
        assert tomli.loads((entry / "identity.toml").read_text()) == {"llm_tool_cli_cache": "global"}
        (entry / "data").write_bytes(b"shared")

        assert cache_storage(root).global_entry().unwrap() == entry
        assert (entry / "data").read_bytes() == b"shared"
        assert not (root / "projects").exists()
        assert not list(root.rglob("*.lock"))

    def test_global_entry__simultaneous_first_access_shares_a_complete_entry(
        self, tmp_path: Path, mocker: MockerFixture
    ) -> None:
        cache = cache_storage(tmp_path)
        writers = Barrier(2, timeout=5)

        def write_together(path: Path, marker: CacheMarker) -> None:
            writers.wait()
            _write_identity(path, marker)

        mocker.patch("llm_tool_cli.tool_cache.storage._write_identity", side_effect=write_together)
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(cache.global_entry)
            second = pool.submit(cache.global_entry)
            assert first.result().unwrap() == second.result().unwrap() == tmp_path / "global"
        assert list(tmp_path.iterdir()) == [tmp_path / "global"]
        assert tomli.loads((tmp_path / "global/identity.toml").read_text()) == {"llm_tool_cli_cache": "global"}

    def test_global_entry__publication_failure_preserves_cause_and_allows_retry(
        self, tmp_path: Path, mocker: MockerFixture
    ) -> None:
        cache = cache_storage(tmp_path)
        cause = PermissionError("Cannot publish entry")
        failure = mocker.patch.object(Path, "rename", side_effect=cause)
        problem = cache.global_entry().unwrap_err()[0]
        assert isinstance(problem, errors.AccessFailed)
        assert problem.path == tmp_path
        assert problem.cause == cause
        assert not list(tmp_path.iterdir())
        mocker.stop(failure)
        assert cache.global_entry().unwrap() == tmp_path / "global"

    def test_project_entry__aliases_reuse_payload_and_same_named_projects_are_separate(self, tmp_path: Path) -> None:
        root = tmp_path / "cache"
        project = ProjectRootPath(tmp_path / "first" / "project")
        project.mkdir(parents=True)
        alias = tmp_path / "alias"
        alias.symlink_to(project, target_is_directory=True)
        other = ProjectRootPath(tmp_path / "second" / "project")
        cache = cache_storage(root)
        assert not root.exists()

        with selected_project(project):
            entry = cache.project_entry().unwrap()
            assert entry == root / "projects" / path_hash(project)
            marker = tomli.loads((entry / "identity.toml").read_text())
            assert marker == {"llm_tool_cli_cache": f"projects/{entry.name}"}
            (entry / "data").write_bytes(b"first")

        with selected_project(resolve_project_root(alias).unwrap()):
            assert cache.project_entry().unwrap() == entry
            assert (entry / "data").read_bytes() == b"first"
        with selected_project(other):
            other_entry = cache.project_entry().unwrap()
            assert other_entry == root / "projects" / path_hash(other)
            assert other_entry != entry
            assert not (other_entry / "data").exists()
        assert not other.exists()
        assert not (root / "global").exists()
        assert not list(root.rglob("*.lock"))

    def test_project_entry__requires_active_project_before_cache_access(self, tmp_path: Path) -> None:
        cache = cache_storage(tmp_path)
        with pytest.raises(ContextValueNotSet):
            cache.project_entry()
        with pytest.raises(ContextValueNotSet):
            cache.clean_project()
        with pytest.raises(ContextValueNotSet), cache.project_lock(name=PathSegment("write"), timeout=0):
            pytest.fail("A project lock requires an active project")
        assert not list(tmp_path.iterdir())

    def test_global_entry__reuses_and_cleans_equivalent_toml(self, tmp_path: Path) -> None:
        entry = tmp_path / "global"
        entry.mkdir()
        marker = entry / "identity.toml"
        serialized = b"# Same marker, different formatting\r\nllm_tool_cli_cache='global'\r\n"
        marker.write_bytes(serialized)
        (entry / "data").write_bytes(b"cached")
        cache = cache_storage(tmp_path)

        assert cache.global_entry().unwrap() == entry
        assert marker.read_bytes() == serialized
        assert (entry / "data").read_bytes() == b"cached"

        assert cache.clean_all().unwrap()
        assert not entry.exists()

    def test_project_lock__nested_lock_retains_the_outer_scope(self, tmp_path: Path) -> None:
        cache = cache_storage(tmp_path)
        project = ProjectRootPath(tmp_path / "project")
        path = tmp_path / "projects" / path_hash(project) / "write.lock"
        with selected_project(project), cache.project_lock(name=PathSegment("write"), timeout=0) as outer:
            outer.unwrap()
            assert path.is_file()
            with cache.project_lock(name=PathSegment("write"), timeout=0) as inner:
                inner.unwrap()
            with pytest.raises(Timeout), FileLock(path, timeout=0, preserve_lock_file=True):
                pytest.fail("The outer lock must still exclude contenders")
        with FileLock(path, timeout=0, preserve_lock_file=True):
            pass

    def test_global_lock__body_failure_releases_lock(self, tmp_path: Path) -> None:
        cache = cache_storage(tmp_path)
        path = tmp_path / "global/refresh.lock"
        with pytest.raises(ValueError, match="caller failed"):
            with cache.global_lock(name=PathSegment("refresh"), timeout=0) as acquired:
                acquired.unwrap()
                assert path.is_file()
                raise ValueError("caller failed")
        with FileLock(path, timeout=0, preserve_lock_file=True):
            pass

    @pytest.mark.parametrize(
        "content",
        [
            b"unrelated data",
            b"\xff",
            b"",
            b'llm_tool_cli_cache = " global "\n',
            b"llm_tool_cli_cache = 42\n",
            b'llm_tool_cli_cache = "global"\nextra = true\n',
            b'llm_tool_cli_cache = "global"\nllm_tool_cli_cache = "global"\n',
        ],
    )
    def test_global_entry__malformed_markers_prevent_reuse_and_deletion(self, tmp_path: Path, content: bytes) -> None:
        entry = tmp_path / "global"
        entry.mkdir()
        marker = entry / "identity.toml"
        marker.write_bytes(content)
        (entry / "data").write_bytes(b"unrelated")
        cache = cache_storage(tmp_path)

        problem = cache.global_entry().unwrap_err()[0]
        assert isinstance(problem, errors.AccessFailed)
        assert problem.path == entry
        with cache.global_lock(name=PathSegment("refresh"), timeout=0) as acquired:
            assert acquired.unwrap_err() == [problem]
        assert not (entry / "refresh.lock").exists()
        assert not cache.clean_global().unwrap()
        assert not cache.clean_all().unwrap()

        assert marker.read_bytes() == content
        assert (entry / "data").read_bytes() == b"unrelated"

    @pytest.mark.parametrize("kind", ["missing", "dangling", "directory"])
    def test_global_entry__requires_a_regular_marker_for_reuse_and_deletion(self, tmp_path: Path, kind: str) -> None:
        root = tmp_path / "cache"
        entry = root / "global"
        entry.mkdir(parents=True)
        (entry / "data").write_bytes(b"unrelated")
        marker = entry / "identity.toml"
        outside = tmp_path / "outside"
        if kind == "dangling":
            marker.symlink_to(outside)
        elif kind == "directory":
            marker.mkdir()
        cache = cache_storage(root)

        assert isinstance(cache.global_entry().unwrap_err()[0], errors.AccessFailed)
        assert not cache.clean_global().unwrap()
        assert not cache.clean_all().unwrap()

        assert (entry / "data").read_bytes() == b"unrelated"
        assert not outside.exists()
        if kind == "dangling":
            assert marker.is_symlink()
        elif kind == "directory":
            assert marker.is_dir()
        else:
            assert not marker.exists()

    @pytest.mark.parametrize("valid", [True, False])
    def test_global_entry__checks_linked_marker_for_reuse_but_skips_cleanup(self, tmp_path: Path, valid: bool) -> None:
        cache = cache_storage(tmp_path / "cache")
        entry = cache.root / "global"
        entry.mkdir(parents=True)
        (entry / "data").write_bytes(b"cached")
        target = tmp_path / "marker.toml"
        identity = "global" if valid else "projects/" + "a" * 64
        contents = f'llm_tool_cli_cache = "{identity}"\n'
        target.write_text(contents, encoding="utf-8")
        marker = entry / "identity.toml"
        marker.symlink_to(target)

        result = cache.global_entry()
        if valid:
            assert result.unwrap() == entry
        else:
            assert isinstance(result.unwrap_err()[0], errors.AccessFailed)
        assert not cache.clean_global().unwrap()
        assert not cache.clean_all().unwrap()
        assert marker.is_symlink()
        assert target.read_text(encoding="utf-8") == contents
        assert (entry / "data").read_bytes() == b"cached"

    @pytest.mark.parametrize(("source", "target"), [("first", "second"), ("first", "global"), ("global", "second")])
    def test_clean_all__copied_marker_cannot_authorize_reuse_or_deletion_at_another_path(
        self, tmp_path: Path, source: str, target: str
    ) -> None:
        root = tmp_path / "cache"
        first = ProjectRootPath(tmp_path / "first")
        second = ProjectRootPath(tmp_path / "second")
        owned = cached_entry(root, project_root=first if source == "first" else None)
        copied = root / "global" if target == "global" else root / "projects" / path_hash(second)
        copied.mkdir(parents=True)
        marker = (owned / "identity.toml").read_bytes()
        (copied / "identity.toml").write_bytes(marker)
        (copied / "data").write_bytes(b"unrelated")
        cache = cache_storage(root)

        with selected_project(second):
            acquired = cache.global_entry() if target == "global" else cache.project_entry()
            problem = acquired.unwrap_err()[0]
            assert isinstance(problem, errors.AccessFailed)
            assert problem.path == copied
            cleanup = cache.clean_global() if target == "global" else cache.clean_project()
        assert not cleanup.unwrap()
        assert cache.clean_all().unwrap()
        assert not owned.exists()
        assert not cache.clean_all().unwrap()
        assert (copied / "identity.toml").read_bytes() == marker
        assert (copied / "data").read_bytes() == b"unrelated"

    @pytest.mark.parametrize("timeout", [0.0, 0.05])
    def test_project_lock__only_the_same_name_in_the_same_entry_contends(self, tmp_path: Path, timeout: float) -> None:
        root = tmp_path / "cache"
        project = ProjectRootPath(tmp_path / "project")
        entry = cached_entry(root, project_root=project)
        path = entry / "write.lock"
        cache = cache_storage(root)
        name = PathSegment("write")
        with selected_project(project), held_lock(path):
            with cache.project_lock(name=name, timeout=timeout) as acquired:
                problem = acquired.unwrap_err()[0]
                assert isinstance(problem, lock_errors.Timeout)
                assert problem.path == path
                assert problem.timeout == timeout
                assert isinstance(problem.cause, Timeout)
            assert cache.project_entry().unwrap() == entry
            with cache.project_lock(name=PathSegment("refresh"), timeout=0) as different_name:
                different_name.unwrap()
                assert (entry / "refresh.lock").is_file()
            with cache.global_lock(name=name, timeout=0) as shared:
                shared.unwrap()
                assert (root / "global/write.lock").is_file()
            with (
                selected_project(ProjectRootPath(tmp_path / "second")),
                cache.project_lock(name=name, timeout=0) as other,
            ):
                other.unwrap()
                assert (cache.project_entry().unwrap() / "write.lock").is_file()
            with cache_storage(tmp_path / "other").project_lock(name=name, timeout=0) as independent:
                independent.unwrap()
        assert not (root / "cache.lock").exists()
        assert (entry / "payload" / "versions" / "first").read_bytes() == b"cached first revision"

    def test_global_lock__same_name_excludes_competitors_but_allows_entry_access(self, tmp_path: Path) -> None:
        cache = cache_storage(tmp_path)
        entry = cache.global_entry().unwrap()
        path = entry / "refresh.lock"
        with held_lock(path):
            with cache.global_lock(name=PathSegment("refresh"), timeout=0) as acquired:
                problem = acquired.unwrap_err()[0]
                assert isinstance(problem, lock_errors.Timeout)
                assert problem.path == path
            assert cache.global_entry().unwrap() == entry
            with cache.global_lock(name=PathSegment("write"), timeout=0) as independent:
                independent.unwrap()
                assert (entry / "write.lock").is_file()

    def test_global_entry__unusable_root_is_preserved(self, tmp_path: Path) -> None:
        root = tmp_path / "cache"
        root.write_text("unrelated")
        assert isinstance(cache_storage(root).global_entry().unwrap_err()[0], errors.AccessFailed)
        assert root.read_text() == "unrelated"

    def test_global_lock__native_lock_failure_retains_path_and_cause(
        self, tmp_path: Path, mocker: MockerFixture
    ) -> None:
        cause = PermissionError("denied")
        mocker.patch("llm_tool_cli.file_locks.files.FileLock", side_effect=cause)
        with cache_storage(tmp_path).global_lock(name=PathSegment("refresh"), timeout=0) as acquired:
            problem = acquired.unwrap_err()[0]
            assert isinstance(problem, lock_errors.AccessFailed)
            assert problem.path == tmp_path / "global/refresh.lock"
            assert problem.cause == cause

    def test_global_entry__marker_write_failure_retains_cause_and_allows_retry(
        self, tmp_path: Path, mocker: MockerFixture
    ) -> None:
        cause = PermissionError("Marker write denied")
        failure = mocker.patch("llm_tool_cli.tool_cache.storage.tomli_w.dump", side_effect=cause)
        cache = cache_storage(tmp_path)
        problem = cache.global_entry().unwrap_err()[0]
        assert isinstance(problem, errors.AccessFailed)
        assert problem.path == tmp_path
        assert problem.cause == cause
        assert not (tmp_path / "global").exists()
        mocker.stop(failure)
        assert cache.global_entry().unwrap() == tmp_path / "global"

    def test_clean_project__only_inspects_the_selected_project(self, tmp_path: Path, mocker: MockerFixture) -> None:
        root = tmp_path / "cache"
        project = ProjectRootPath(tmp_path / "first")
        selected = cached_entry(root, project_root=project)
        other = cached_entry(root, project_root=ProjectRootPath(tmp_path / "second"))
        shared = cached_entry(root)
        cache = cache_storage(root)
        inspected = mocker.spy(Path, "stat")
        listed = mocker.spy(Path, "iterdir")

        with selected_project(project):
            assert cache.clean_project().unwrap()
            assert not cache.clean_project().unwrap()

        assert not {other, shared}.intersection(call.args[0] for call in inspected.call_args_list)
        assert root / "projects" not in [call.args[0] for call in listed.call_args_list]
        assert not selected.exists()
        for preserved in (other, shared):
            assert (preserved / "payload" / "versions" / "first").read_bytes() == b"cached first revision"

    def test_clean_global__does_not_inspect_projects(self, tmp_path: Path, mocker: MockerFixture) -> None:
        root = tmp_path / "cache"
        project = cached_entry(root, project_root=ProjectRootPath(tmp_path / "project"))
        shared = cached_entry(root)
        cache = cache_storage(root)
        inspected = mocker.spy(Path, "stat")

        assert cache.clean_global().unwrap()
        assert not cache.clean_global().unwrap()

        assert not {project, project.parent}.intersection(call.args[0] for call in inspected.call_args_list)
        assert not shared.exists()
        assert (project / "payload" / "versions" / "first").read_bytes() == b"cached first revision"

    def test_clean_all__missing_root_does_not_create_directories_or_lock(self, tmp_path: Path) -> None:
        root = CacheRootPath(tmp_path / "absent" / "cache")

        cache = cache_storage(root)
        with selected_project(ProjectRootPath(tmp_path / "project")):
            assert not cache.clean_project().unwrap()
        assert not cache.clean_global().unwrap()
        assert not cache.clean_all().unwrap()
        assert not root.parent.exists()

    def test_clean_all__empty_cache_stays_empty_on_repeated_cleanup(self, tmp_path: Path) -> None:
        root = CacheRootPath(tmp_path)

        cache = cache_storage(root)
        assert not cache.clean_all().unwrap()
        with selected_project(ProjectRootPath(tmp_path / "project")):
            assert not cache.clean_project().unwrap()
        assert not cache.clean_global().unwrap()
        assert not cache_storage(root).clean_all().unwrap()
        assert not list(root.iterdir())

    def test_clean_all__removes_all_owned_entries_and_versions_preserving_unrelated_data(self, tmp_path: Path) -> None:
        root = CacheRootPath(tmp_path / "cache")
        entries = [
            cached_entry(root),
            cached_entry(root, project_root=ProjectRootPath(tmp_path / "first")),
            cached_entry(root, project_root=ProjectRootPath(tmp_path / "second")),
        ]
        unmanaged = root / "projects" / "notes"
        unmanaged.mkdir()
        copied_marker = (entries[1] / "identity.toml").read_bytes()
        (unmanaged / "identity.toml").write_bytes(copied_marker)
        unrelated = [root / "notes", root / "projects" / "file", unmanaged / "data"]
        for path in unrelated:
            path.write_bytes(b"unrelated content")

        assert cache_storage(root).clean_all().unwrap()

        assert all(not entry.exists() for entry in entries)
        assert all(path.read_bytes() == b"unrelated content" for path in unrelated)
        assert (unmanaged / "identity.toml").read_bytes() == copied_marker
        assert not (root / "cache.lock").exists()
        assert not cache_storage(root).clean_all().unwrap()

    @pytest.mark.parametrize("level", ["global", "projects", "project"])
    @pytest.mark.parametrize("kind", ["file", "symlink"])
    def test_clean_all__skips_files_and_symlinked_directories_even_when_entries_can_be_reused(  # noqa: CCR001
        self, tmp_path: Path, level: str, kind: str
    ) -> None:
        root = CacheRootPath(tmp_path / "cache")
        outside = tmp_path / "outside"
        project = ProjectRootPath(tmp_path / "project")
        owned = cached_entry(outside, project_root=None if level == "global" else project)
        target = owned.parent if level == "projects" else owned
        path = root / target.relative_to(outside)
        path.parent.mkdir(parents=True)
        if kind == "file":
            path.write_bytes(b"unrelated")
        else:
            path.symlink_to(target, target_is_directory=True)
        cache = cache_storage(root)

        with selected_project(project):
            acquired = cache.global_entry() if level == "global" else cache.project_entry()
            if kind == "file":
                assert isinstance(acquired.unwrap_err()[0], errors.AccessFailed)
            else:
                entry = acquired.unwrap()
                assert entry == root / owned.relative_to(outside)
                assert (entry / "payload/versions/first").read_bytes() == b"cached first revision"
            assert not cache.clean_project().unwrap()
        assert not cache.clean_global().unwrap()
        assert not cache.clean_all().unwrap()

        assert (owned / "payload" / "versions" / "first").read_bytes() == b"cached first revision"
        if kind == "file":
            assert path.read_bytes() == b"unrelated"
        else:
            assert path.is_symlink()

    def test_clean_all__payload_symlinks_are_unlinked_without_touching_their_targets(self, tmp_path: Path) -> None:
        root = CacheRootPath(tmp_path / "cache")
        outside = tmp_path / "source"
        outside.mkdir()
        (outside / "guide").write_bytes(b"source content")
        entry = cache_storage(root).global_entry().unwrap()
        (entry / "payload").mkdir()
        (entry / "linked-directory").symlink_to(outside, target_is_directory=True)
        (entry / "payload" / "linked-file").symlink_to(outside / "guide")
        (entry / "dangling-link").symlink_to(tmp_path / "absent")

        assert cache_storage(root).clean_all().unwrap()

        assert not entry.exists()
        assert (outside / "guide").read_bytes() == b"source content"

    def test_clean_all__entry_access_and_cleanup_ignore_a_root_lock(self, tmp_path: Path) -> None:
        root = CacheRootPath(tmp_path / "cache")
        root.mkdir()
        project = ProjectRootPath(tmp_path / "project")
        cache = cache_storage(root)
        with held_lock(root / "cache.lock"), selected_project(project):
            entry = cache.project_entry().unwrap()
            shared = cache.global_entry().unwrap()
            assert cache.clean_project().unwrap()
            assert not entry.exists()
            assert cache.clean_global().unwrap()
            assert not shared.exists()
            cache.project_entry().unwrap()
            assert cache.clean_all().unwrap()
            assert not entry.exists()
            assert (root / "cache.lock").is_file()

    def test_clean_all__inspection_failure_retains_cause_and_payload(
        self, tmp_path: Path, mocker: MockerFixture
    ) -> None:
        root = CacheRootPath(tmp_path / "cache")
        entry = cached_entry(root)
        cause = PermissionError(13, "Unreadable identity", str(entry / "identity.toml"))
        mocker.patch("pathlib.Path.read_text", side_effect=cause)

        problem = cache_storage(root).clean_all().unwrap_err()[0]

        assert isinstance(problem, errors.AccessFailed)
        assert problem.path == root
        assert problem.cause == cause
        assert (entry / "payload" / "versions" / "first").exists()
        assert not (root / "cache.lock").exists()

    def test_clean_all__failed_deletion_reports_partial_cleanup_and_keeps_ownership_for_retry(
        self, tmp_path: Path, mocker: MockerFixture
    ) -> None:
        root = CacheRootPath(tmp_path / "cache")
        entry = cached_entry(root)
        cause = PermissionError(13, "Cannot delete second revision", str(entry / "payload"))

        def fail_after_removing_file(path: Path) -> None:
            (path / "versions" / "first").unlink()
            raise cause

        removal = mocker.patch("llm_tool_cli.tool_cache.storage.shutil.rmtree", side_effect=fail_after_removing_file)

        problem = cache_storage(root).clean_all().unwrap_err()[0]

        assert isinstance(problem, errors.CleanupFailed)
        assert problem.path == root
        assert problem.entry == entry
        assert problem.cause == cause
        assert "partially" in problem.format_message()
        assert not (entry / "payload" / "versions" / "first").exists()
        assert (entry / "identity.toml").is_file()
        mocker.stop(removal)
        assert cache_storage(root).clean_all().unwrap()

    def test_clean_all__failed_final_directory_removal_restores_ownership_for_retry(
        self, tmp_path: Path, mocker: MockerFixture
    ) -> None:
        root = tmp_path / "cache"
        entry = cached_entry(root, project_root=ProjectRootPath(tmp_path / "project"))
        cause = PermissionError(13, "Cannot remove entry", str(entry))

        def fail_when_empty(path: Path) -> None:
            assert path == entry
            assert not list(path.iterdir())
            raise cause

        removal = mocker.patch.object(Path, "rmdir", autospec=True, side_effect=fail_when_empty)
        problem = cache_storage(root).clean_all().unwrap_err()[0]
        mocker.stop(removal)

        assert isinstance(problem, errors.CleanupFailed)
        assert problem.path == root
        assert problem.entry == entry
        assert problem.cause == cause
        assert (entry / "identity.toml").is_file()
        assert cache_storage(root).clean_all().unwrap()
        assert not entry.exists()

    @pytest.mark.parametrize("change", ["new_file", "replacement_directory"])
    def test_clean_all__failed_removal_does_not_claim_unrelated_data(
        self, tmp_path: Path, mocker: MockerFixture, change: str
    ) -> None:
        cache = cache_storage(tmp_path)
        entry = cached_entry(tmp_path)
        cause = PermissionError(13, "Cannot remove entry", str(entry))

        def change_before_removal(path: Path) -> None:
            assert path == entry
            assert not list(path.iterdir())
            if change == "new_file":
                (path / "notes").write_bytes(b"unrelated")
            else:
                path.rename(tmp_path / "original")
                path.mkdir()
            raise cause

        removal = mocker.patch.object(Path, "rmdir", autospec=True, side_effect=change_before_removal)
        problem = cache.clean_all().unwrap_err()[0]
        mocker.stop(removal)

        assert isinstance(problem, errors.CleanupFailed)
        assert problem.entry == entry
        assert problem.cause == cause
        assert not (entry / "identity.toml").exists()
        assert not cache.clean_all().unwrap()
        assert entry.is_dir()
        if change == "new_file":
            assert (entry / "notes").read_bytes() == b"unrelated"
        else:
            assert not list(entry.iterdir())

    def test_clean_all__regular_file_root_fails_without_removing_it(self, tmp_path: Path) -> None:
        root = CacheRootPath(tmp_path / "cache")
        root.write_bytes(b"unrelated")

        problem = cache_storage(root).clean_all().unwrap_err()[0]

        assert isinstance(problem, errors.AccessFailed)
        assert problem.path == root
        assert root.read_bytes() == b"unrelated"

    def test_global_lock__contends_through_a_symlink_and_reports_the_entry_path(self, tmp_path: Path) -> None:
        root = CacheRootPath(tmp_path / "cache")
        entry = cached_entry(root)
        target = tmp_path / "external.lock"
        lock_path = entry / "write.lock"
        lock_path.symlink_to(target)
        cache = cache_storage(root)

        with held_lock(target), cache.global_lock(name=PathSegment("write"), timeout=0) as blocked:
            [problem] = blocked.unwrap_err()
            assert isinstance(problem, lock_errors.Timeout)
            assert problem.path == lock_path
        with cache.global_lock(name=PathSegment("write"), timeout=0) as acquired:
            acquired.unwrap()
        assert lock_path.is_symlink()
        assert cache.clean_global().unwrap()
        assert not entry.exists()
        assert target.is_file()
