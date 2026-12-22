import shutil
from pathlib import Path

import pytest
import tomli
from filelock import FileLock, Timeout
from pytest_mock import MockerFixture

from llm_tool_cli.file_locks.tests.helpers import held_lock
from llm_tool_cli.paths import CacheRootPath, ProjectRootPath
from llm_tool_cli.paths import errors as path_errors
from llm_tool_cli.paths import path_hash, resolve_project_root
from llm_tool_cli.tool_cache import errors
from llm_tool_cli.tool_cache.entities import CacheMarker
from llm_tool_cli.tool_cache.storage import _write_identity
from llm_tool_cli.tool_cache.tests.helpers import cached_entry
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
        access = cache.global_entry()
        assert not root.exists()

        with access as acquired:
            entry = acquired.unwrap()
            assert entry == root / "global"
            assert tomli.loads((entry / "identity.toml").read_text()) == {"llm_tool_cli_cache": "global"}
            (entry / "data").write_bytes(b"shared")

        with cache_storage(root).global_entry() as acquired:
            assert acquired.unwrap() == entry
            assert (entry / "data").read_bytes() == b"shared"
        assert not (root / "projects").exists()

    def test_project_entry__aliases_reuse_payload_and_same_named_projects_are_separate(self, tmp_path: Path) -> None:
        root = tmp_path / "cache"
        project = ProjectRootPath(tmp_path / "first" / "project")
        project.mkdir(parents=True)
        alias = tmp_path / "alias"
        alias.symlink_to(project, target_is_directory=True)
        other = ProjectRootPath(tmp_path / "second" / "project")
        cache = cache_storage(root)
        access = cache.project_entry(project)
        assert not root.exists()

        with access as acquired:
            entry = acquired.unwrap()
            assert entry == root / "projects" / path_hash(project)
            marker = tomli.loads((entry / "identity.toml").read_text())
            assert marker == {"llm_tool_cli_cache": f"projects/{entry.name}"}
            (entry / "data").write_bytes(b"first")

        with cache.project_entry(resolve_project_root(alias).unwrap()) as acquired:
            assert acquired.unwrap() == entry
            assert (entry / "data").read_bytes() == b"first"
        with cache.project_entry(other) as acquired:
            assert acquired.unwrap() == root / "projects" / path_hash(other)
            assert acquired.unwrap() != entry
            assert not (acquired.unwrap() / "data").exists()
        assert not other.exists()
        assert not (root / "global").exists()

    def test_global_entry__reuses_and_cleans_equivalent_toml(self, tmp_path: Path) -> None:
        entry = tmp_path / "global"
        entry.mkdir()
        marker = entry / "identity.toml"
        serialized = b"# Same marker, different formatting\r\nllm_tool_cli_cache='global'\r\n"
        marker.write_bytes(serialized)
        (entry / "data").write_bytes(b"cached")
        cache = cache_storage(tmp_path)

        with cache.global_entry() as acquired:
            assert acquired.unwrap() == entry
            assert marker.read_bytes() == serialized
            assert (entry / "data").read_bytes() == b"cached"

        assert cache.clean_all().unwrap()
        assert not entry.exists()

    def test_project_entry__nested_global_entry_shares_the_lock_until_both_scopes_exit(self, tmp_path: Path) -> None:
        cache = cache_storage(tmp_path)
        with cache.project_entry(ProjectRootPath(tmp_path / "project")) as outer:
            with cache.global_entry() as inner:
                assert inner.unwrap() != outer.unwrap()
            with pytest.raises(Timeout), FileLock(tmp_path / "cache.lock", timeout=0, preserve_lock_file=True):
                pass
        with FileLock(tmp_path / "cache.lock", timeout=0, preserve_lock_file=True):
            pass

    def test_global_entry__body_failure_releases_lock(self, tmp_path: Path) -> None:
        with pytest.raises(ValueError, match="caller failed"):
            with cache_storage(tmp_path).global_entry() as acquired:
                acquired.unwrap()
                raise ValueError("caller failed")
        with FileLock(tmp_path / "cache.lock", timeout=0, preserve_lock_file=True):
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

        with cache.global_entry() as acquired:
            problem = acquired.unwrap_err()[0]
            assert isinstance(problem, errors.AccessFailed)
            assert problem.path == entry
        assert not cache.clean_global().unwrap()
        assert not cache.clean_all().unwrap()

        assert marker.read_bytes() == content
        assert (entry / "data").read_bytes() == b"unrelated"

    @pytest.mark.parametrize("kind", ["missing", "symlink", "directory"])
    def test_global_entry__requires_a_regular_marker_for_reuse_and_deletion(self, tmp_path: Path, kind: str) -> None:
        root = tmp_path / "cache"
        entry = root / "global"
        entry.mkdir(parents=True)
        (entry / "data").write_bytes(b"unrelated")
        marker = entry / "identity.toml"
        outside = tmp_path / "outside"
        outside.write_bytes(b'llm_tool_cli_cache = "global"\n')
        if kind == "symlink":
            marker.symlink_to(outside)
        elif kind == "directory":
            marker.mkdir()
        cache = cache_storage(root)

        with cache.global_entry() as acquired:
            assert isinstance(acquired.unwrap_err()[0], errors.AccessFailed)
        assert not cache.clean_global().unwrap()
        assert not cache.clean_all().unwrap()

        assert (entry / "data").read_bytes() == b"unrelated"
        assert outside.read_bytes() == b'llm_tool_cli_cache = "global"\n'
        if kind == "symlink":
            assert marker.is_symlink()
        elif kind == "directory":
            assert marker.is_dir()
        else:
            assert not marker.exists()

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

        access = cache.global_entry() if target == "global" else cache.project_entry(second)
        with access as acquired:
            problem = acquired.unwrap_err()[0]
            assert isinstance(problem, errors.AccessFailed)
            assert problem.path == copied
        cleanup = cache.clean_global() if target == "global" else cache.clean_project(second)
        assert not cleanup.unwrap()
        assert cache.clean_all().unwrap()
        assert not owned.exists()
        assert not cache.clean_all().unwrap()
        assert (copied / "identity.toml").read_bytes() == marker
        assert (copied / "data").read_bytes() == b"unrelated"

    def test_project_entry__timeout_preserves_global_payload_and_other_roots_remain_available(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "cache"
        entry = cached_entry(root)
        project = ProjectRootPath(tmp_path / "project")
        with held_lock(root / "cache.lock"):
            with cache_storage(root).project_entry(project) as acquired:
                problem = acquired.unwrap_err()[0]
                assert isinstance(problem, errors.LockTimeout)
                assert problem.path == root
                assert problem.timeout == 0.05
                assert isinstance(problem.cause, Timeout)
            with cache_storage(tmp_path / "other").project_entry(project) as independent:
                assert independent.unwrap().is_dir()
        assert not (root / "projects").exists()
        assert (entry / "payload" / "versions" / "first").read_bytes() == b"cached first revision"

    def test_global_entry__unusable_root_is_preserved(self, tmp_path: Path) -> None:
        root = tmp_path / "cache"
        root.write_text("unrelated")
        with cache_storage(root).global_entry() as acquired:
            assert isinstance(acquired.unwrap_err()[0], errors.AccessFailed)
        assert root.read_text() == "unrelated"

    def test_global_entry__native_lock_failure_retains_root_and_cause(
        self, tmp_path: Path, mocker: MockerFixture
    ) -> None:
        cause = PermissionError("denied")
        mocker.patch("llm_tool_cli.file_locks.files.FileLock", side_effect=cause)
        with cache_storage(tmp_path).global_entry() as acquired:
            problem = acquired.unwrap_err()[0]
            assert isinstance(problem, errors.AccessFailed)
            assert problem.path == tmp_path
            assert problem.cause == cause

    def test_global_entry__marker_write_failure_retains_cause_and_releases_lock(
        self, tmp_path: Path, mocker: MockerFixture
    ) -> None:
        cause = PermissionError("Marker write denied")
        mocker.patch("llm_tool_cli.tool_cache.storage.tomli_w.dump", side_effect=cause)

        with cache_storage(tmp_path).global_entry() as acquired:
            problem = acquired.unwrap_err()[0]
            assert isinstance(problem, errors.AccessFailed)
            assert problem.path == tmp_path
            assert problem.cause == cause

        with FileLock(tmp_path / "cache.lock", timeout=0, preserve_lock_file=True):
            pass

    def test_clean_project__only_inspects_the_selected_project(self, tmp_path: Path, mocker: MockerFixture) -> None:
        root = tmp_path / "cache"
        project = ProjectRootPath(tmp_path / "first")
        selected = cached_entry(root, project_root=project)
        other = cached_entry(root, project_root=ProjectRootPath(tmp_path / "second"))
        shared = cached_entry(root)
        cache = cache_storage(root)
        inspected = mocker.spy(Path, "lstat")
        listed = mocker.spy(Path, "iterdir")

        assert cache.clean_project(project).unwrap()
        assert not cache.clean_project(project).unwrap()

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
        inspected = mocker.spy(Path, "lstat")

        assert cache.clean_global().unwrap()
        assert not cache.clean_global().unwrap()

        assert not {project, project.parent}.intersection(call.args[0] for call in inspected.call_args_list)
        assert not shared.exists()
        assert (project / "payload" / "versions" / "first").read_bytes() == b"cached first revision"

    def test_clean_all__missing_root_does_not_create_directories_or_lock(self, tmp_path: Path) -> None:
        root = CacheRootPath(tmp_path / "absent" / "cache")

        cache = cache_storage(root)
        assert not cache.clean_project(ProjectRootPath(tmp_path / "project")).unwrap()
        assert not cache.clean_global().unwrap()
        assert not cache.clean_all().unwrap()
        assert not root.parent.exists()

    def test_clean_all__empty_cache_keeps_the_same_lock_file_on_repeated_cleanup(self, tmp_path: Path) -> None:
        root = CacheRootPath(tmp_path)

        cache = cache_storage(root)
        assert not cache.clean_all().unwrap()
        inode = (root / "cache.lock").stat().st_ino
        assert not cache.clean_project(ProjectRootPath(tmp_path / "project")).unwrap()
        assert not cache.clean_global().unwrap()
        assert not cache_storage(root).clean_all().unwrap()
        assert (root / "cache.lock").stat().st_ino == inode
        assert list(root.iterdir()) == [root / "cache.lock"]

    def test_clean_all__removes_all_owned_entries_and_versions_preserving_unrelated_data(self, tmp_path: Path) -> None:
        root = CacheRootPath(tmp_path / "cache")
        entries = [
            cached_entry(root),
            cached_entry(root, project_root=ProjectRootPath(tmp_path / "first")),
            cached_entry(root, project_root=ProjectRootPath(tmp_path / "second")),
        ]
        unmanaged = root / "projects" / "notes"
        unmanaged.mkdir()
        unrelated = [root / "notes", root / "projects" / "file", unmanaged / "data"]
        for path in unrelated:
            path.write_bytes(b"unrelated content")
        inode = (root / "cache.lock").stat().st_ino

        assert cache_storage(root).clean_all().unwrap()

        assert all(not entry.exists() for entry in entries)
        assert all(path.read_bytes() == b"unrelated content" for path in unrelated)
        assert (root / "cache.lock").stat().st_ino == inode
        assert not cache_storage(root).clean_all().unwrap()
        with FileLock(root / "cache.lock", timeout=0, preserve_lock_file=True):
            pass

    @pytest.mark.parametrize("level", ["global", "projects", "project"])
    @pytest.mark.parametrize(
        ("kind", "expected_error"), [("file", errors.AccessFailed), ("symlink", path_errors.InvalidProjectPath)]
    )
    def test_clean_all__unmanaged_cache_layout_is_never_traversed_or_removed(
        self,
        tmp_path: Path,
        level: str,
        kind: str,
        expected_error: type[errors.AccessFailed | path_errors.InvalidProjectPath],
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

        access = cache.global_entry() if level == "global" else cache.project_entry(project)
        with access as acquired:
            assert isinstance(acquired.unwrap_err()[0], expected_error)
        assert not cache.clean_global().unwrap()
        assert not cache.clean_project(project).unwrap()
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
        with cache_storage(root).global_entry() as acquired:
            entry = acquired.unwrap()
            (entry / "payload").mkdir()
            (entry / "linked-directory").symlink_to(outside, target_is_directory=True)
            (entry / "payload" / "linked-file").symlink_to(outside / "guide")
            (entry / "dangling-link").symlink_to(tmp_path / "absent")

        assert cache_storage(root).clean_all().unwrap()

        assert not entry.exists()
        assert (outside / "guide").read_bytes() == b"source content"

    def test_clean_all__cache_lock_blocks_cleanup_and_preserves_cached_data(self, tmp_path: Path) -> None:
        root = CacheRootPath(tmp_path / "cache")
        project = ProjectRootPath(tmp_path / "project")
        entry = cached_entry(root, project_root=project)
        shared = cached_entry(root)
        cache = cache_storage(root)

        with held_lock(root / "cache.lock"):
            for result in (cache.clean_project(project), cache.clean_global(), cache.clean_all()):
                problem = result.unwrap_err()[0]
                assert isinstance(problem, errors.LockTimeout)
                assert problem.path == root

        assert (entry / "payload" / "versions" / "first").exists()
        assert (shared / "payload" / "versions" / "first").exists()
        assert cache.clean_all().unwrap()

    def test_clean_all__cleanup_holds_the_shared_lock_until_deletion_finishes(
        self, tmp_path: Path, mocker: MockerFixture
    ) -> None:
        root = CacheRootPath(tmp_path / "cache")
        cached_entry(root)
        remove = shutil.rmtree

        def check_lock(path: Path) -> None:
            with pytest.raises(Timeout):
                FileLock(root / "cache.lock", timeout=0, preserve_lock_file=True).acquire()
            remove(path)

        mocker.patch("llm_tool_cli.tool_cache.storage.shutil.rmtree", side_effect=check_lock)

        assert cache_storage(root).clean_all().unwrap()

        with FileLock(root / "cache.lock", timeout=0, preserve_lock_file=True):
            pass

    def test_clean_all__inspection_failure_retains_cause_and_releases_lock(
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
        with FileLock(root / "cache.lock", timeout=0, preserve_lock_file=True):
            pass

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

    def test_clean_all__symlinked_lock_is_not_removed_with_disposable_data(self, tmp_path: Path) -> None:
        root = CacheRootPath(tmp_path / "cache")
        entry = shutil.copytree(cached_entry(tmp_path / "source"), root / "global")
        target = entry / "payload" / "versions" / "first"
        lock_path = root / "cache.lock"
        lock_path.symlink_to(target)

        problem = cache_storage(root).clean_all().unwrap_err()[0]

        assert isinstance(problem, path_errors.InvalidProjectPath)
        assert problem.path == str(lock_path)
        assert lock_path.is_symlink()
        assert target.read_bytes() == b"cached first revision"
