import os
import shutil
import stat
from collections.abc import Iterable, Iterator
from contextlib import AbstractContextManager, contextmanager
from itertools import chain
from pathlib import Path

import pydantic
import tomli
import tomli_w

from llm_tool_cli.core.errors import EnvironmentErrors
from llm_tool_cli.core.result import Err, Ok, Result, unwrap_to_error
from llm_tool_cli.file_locks import errors as lock_errors
from llm_tool_cli.file_locks import exclusive_lock
from llm_tool_cli.paths import CacheRootPath, PathSegment, ProjectRootPath, path_hash, resolve_inside_project
from llm_tool_cli.tool_cache import errors
from llm_tool_cli.tool_cache.entities import CacheMarker

_GLOBAL_ENTRY = Path("global")
_PROJECTS = Path("projects")


def _write_identity(path: Path, marker: CacheMarker) -> None:
    """Write a TOML ownership marker; the cache boundary handles filesystem failures."""
    with path.open("xb") as stream:
        tomli_w.dump(marker.model_dump(mode="json"), stream)


class ToolCache:
    """Disposable project and global storage under one resolved root and one lock.

    Use a dedicated cache root separate from persistent tool state.
    Construction does no I/O. Keep the entry open while using its contents.
    The cache reserves identity.toml in each entry for ownership verification.
    """

    __slots__ = ("root", "timeout")

    def __init__(self, *, root: CacheRootPath, timeout: float) -> None:
        self.root = root
        self.timeout = timeout

    def _lock_errors(self, problems: EnvironmentErrors) -> EnvironmentErrors:
        translated: EnvironmentErrors = []
        for problem in problems:
            reported: errors.AccessFailed
            if isinstance(problem, lock_errors.Timeout):
                reported = errors.LockTimeout(path=self.root, timeout=problem.timeout)
            elif isinstance(problem, lock_errors.AccessFailed):
                reported = errors.AccessFailed(path=self.root, reason=problem.reason)
            else:
                translated.append(problem)
                continue
            if problem.cause is not None:
                reported.with_cause(problem.cause)
            translated.append(reported)
        return translated

    def _prepare_root(self, *, create: bool) -> Result[bool]:
        try:
            if create:
                self.root.mkdir(parents=True, exist_ok=True)
            else:
                try:
                    mode = self.root.stat().st_mode
                except FileNotFoundError:
                    return Ok(False)
                if not stat.S_ISDIR(mode):
                    return Err([errors.AccessFailed(path=self.root, reason="Cache root must be a directory.")])
        except OSError as exc:
            return Err([errors.AccessFailed(path=self.root, reason=str(exc)).with_cause(exc)])
        return Ok(True)

    @contextmanager
    def _locked(self, *, create: bool) -> Iterator[Result[bool]]:
        prepared = self._prepare_root(create=create)
        if prepared.is_err() or not prepared.unwrap():
            yield prepared
            return
        path = resolve_inside_project(self.root / "cache.lock", ProjectRootPath(self.root))
        if path.is_err():
            yield Err(path.unwrap_err())
            return
        with exclusive_lock(path.unwrap(), timeout=self.timeout) as locked:
            yield Err(self._lock_errors(locked.unwrap_err())) if locked.is_err() else Ok(True)

    def project_entry(self, project_root: ProjectRootPath) -> AbstractContextManager[Result[Path]]:
        """Acquire projects/<hash> for one resolved project root under the cache lock."""
        return self._entry(_PROJECTS / path_hash(project_root))

    def global_entry(self) -> AbstractContextManager[Result[Path]]:
        """Acquire global storage shared across projects under the same cache lock."""
        return self._entry(_GLOBAL_ENTRY)

    @contextmanager
    def _entry(self, relative_path: Path) -> Iterator[Result[Path]]:
        with self._locked(create=True) as access:
            if access.is_err():
                yield Err(access.unwrap_err())
            else:
                yield self._prepare_entry(relative_path)

    def _mark_entry(self, entry: Path) -> None:
        marker = CacheMarker(llm_tool_cli_cache=entry.relative_to(self.root).as_posix())
        _write_identity(entry / "identity.toml", marker)

    def _is_owned(self, entry: Path) -> bool:
        """Require a real directory and a regular ownership marker for this exact location."""
        path = entry / "identity.toml"
        try:
            if not stat.S_ISDIR(entry.lstat().st_mode) or not stat.S_ISREG(path.lstat().st_mode):
                return False
            marker = CacheMarker.model_validate(tomli.loads(path.read_text(encoding="utf-8")))
        except (FileNotFoundError, UnicodeDecodeError, tomli.TOMLDecodeError, pydantic.ValidationError):
            # A missing or malformed marker can belong to unrelated data.
            return False
        return marker.llm_tool_cli_cache == entry.relative_to(self.root).as_posix()

    @unwrap_to_error
    def _prepare_entry(self, relative_path: Path) -> Result[Path]:
        entry = resolve_inside_project(self.root / relative_path, ProjectRootPath(self.root)).unwrap()
        try:
            if entry.exists():
                if not self._is_owned(entry):
                    return Err([errors.AccessFailed(path=entry, reason="Conflicting cache ownership or identity.")])
            else:
                entry.mkdir(parents=True)
                self._mark_entry(entry)
        except (OSError, UnicodeError) as exc:
            return Err([errors.AccessFailed(path=self.root, reason=str(exc)).with_cause(exc)])
        return Ok(entry)

    def _project_entries(self, name: PathSegment | None = None) -> Iterator[Path]:
        """Select candidates under the lock without following a symlinked projects directory."""
        projects = self.root / _PROJECTS
        try:
            mode = projects.lstat().st_mode
        except FileNotFoundError:
            return
        if not stat.S_ISDIR(mode):
            return
        if name is None:
            yield from sorted(projects.iterdir())
        else:
            yield projects / name

    @staticmethod
    def _remove_payload(entry: Path) -> None:
        # Keep the marker until all payloads are gone so cleanup can be retried.
        for child in sorted(entry.iterdir()):
            if child.name == "identity.toml":
                continue
            if stat.S_ISDIR(child.lstat().st_mode):
                shutil.rmtree(child)
            else:
                child.unlink()

    def _remove_entry(self, entry: Path) -> None:
        original = entry.lstat()
        self._remove_payload(entry)
        (entry / "identity.toml").unlink()
        try:
            entry.rmdir()
        except OSError:
            # Never claim a replacement directory or newly arrived content.
            if os.path.samestat(original, entry.lstat()) and not any(entry.iterdir()):
                self._mark_entry(entry)
            raise

    def clean_project(self, project_root: ProjectRootPath) -> Result[bool]:
        """Remove only the verified entry for this resolved project root."""
        return self._clean(self._project_entries(path_hash(project_root)))

    def clean_global(self) -> Result[bool]:
        """Remove only the verified entry shared across projects."""
        return self._clean((self.root / _GLOBAL_ENTRY,))

    def clean_all(self) -> Result[bool]:
        """Remove the verified global entry and every verified project entry."""
        return self._clean(chain((self.root / _GLOBAL_ENTRY,), self._project_entries()))

    @unwrap_to_error
    def _clean(self, candidates: Iterable[Path]) -> Result[bool]:
        """Inspect and remove selected entries under one lock, leaving an absent root absent."""
        with self._locked(create=False) as access:
            if not access.unwrap():
                return Ok(False)
            try:
                entries = [entry for entry in candidates if self._is_owned(entry)]
            except OSError as exc:
                return Err([errors.AccessFailed(path=self.root, reason=str(exc)).with_cause(exc)])

            for entry in entries:
                try:
                    self._remove_entry(entry)
                except OSError as exc:
                    return Err([errors.CleanupFailed(path=self.root, entry=entry, reason=str(exc)).with_cause(exc)])
            return Ok(bool(entries))
