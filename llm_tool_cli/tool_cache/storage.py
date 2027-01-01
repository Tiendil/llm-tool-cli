import os
import shutil
import stat
import tempfile
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from itertools import chain
from pathlib import Path

import pydantic
import tomli
import tomli_w

from llm_tool_cli.config.project import project_config
from llm_tool_cli.core.result import Err, Ok, Result, unwrap_to_error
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
    """Disposable project and global storage under one resolved root.

    Construction does no I/O. Project operations use the current project.
    Callers choose which operations take a named lock and when to clean up.
    """

    __slots__ = ("_root",)

    def __init__(self, *, root: CacheRootPath) -> None:
        self._root = root

    @property
    def root(self) -> CacheRootPath:
        return self._root

    @staticmethod
    def _project_name() -> PathSegment:
        return path_hash(project_config.get().project_dir)

    def project_entry(self) -> Result[Path]:
        """Prepare the active project's directory without locking it."""
        return self._prepare_entry(_PROJECTS / self._project_name())

    def global_entry(self) -> Result[Path]:
        """Prepare the directory shared across projects without locking it."""
        return self._prepare_entry(_GLOBAL_ENTRY)

    @contextmanager
    def project_lock(self, *, name: PathSegment, timeout: float) -> Iterator[Result[None]]:
        """Hold an exclusive lock in the active project's entry.

        The ``with`` block runs even if acquisition fails. Check the yielded
        result for success or call ``unwrap()`` before doing protected work.
        """
        yield from self._lock(self.project_entry(), name, timeout)

    @contextmanager
    def global_lock(self, *, name: PathSegment, timeout: float) -> Iterator[Result[None]]:
        """Hold an exclusive lock in the shared entry.

        The ``with`` block runs even if acquisition fails. Check the yielded
        result for success or call ``unwrap()`` before doing protected work.
        """
        yield from self._lock(self.global_entry(), name, timeout)

    @staticmethod
    def _lock(entry: Result[Path], name: PathSegment, timeout: float) -> Iterator[Result[None]]:
        if entry.is_err():
            yield Err(entry.unwrap_err())
            return
        directory = entry.unwrap()
        path = resolve_inside_project(directory / f"{name}.lock", ProjectRootPath(directory))
        if path.is_err():
            yield Err(path.unwrap_err())
            return
        with exclusive_lock(path.unwrap(), timeout=timeout) as acquired:
            yield acquired

    def _marker(self, entry: Path) -> CacheMarker:
        return CacheMarker(llm_tool_cli_cache=entry.relative_to(self.root).as_posix())

    def _create_entry(self, entry: Path) -> None:
        """Publish the directory and its marker together for concurrent first use."""
        entry.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=entry.parent) as temporary:
            pending = Path(temporary)
            _write_identity(pending / "identity.toml", self._marker(entry))
            try:
                pending.rename(entry)
            except OSError:
                # Another creator may have published first. Verify its marker below.
                if not entry.exists():
                    raise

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
            if not entry.exists():
                self._create_entry(entry)
            if not self._is_owned(entry):
                return Err([errors.AccessFailed(path=entry, reason="Conflicting cache ownership or identity.")])
        except (OSError, UnicodeError) as exc:
            return Err([errors.AccessFailed(path=self.root, reason=str(exc)).with_cause(exc)])
        return Ok(entry)

    def _project_entries(self, name: PathSegment | None = None) -> Iterator[Path]:
        """Select candidates without following a symlinked projects directory."""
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
                _write_identity(entry / "identity.toml", self._marker(entry))
            raise

    def clean_project(self) -> Result[bool]:
        """Remove only the active project's verified entry."""
        return self._clean(self._project_entries(self._project_name()))

    def clean_global(self) -> Result[bool]:
        """Remove only the verified entry shared across projects."""
        return self._clean((self.root / _GLOBAL_ENTRY,))

    def clean_all(self) -> Result[bool]:
        """Remove the verified global entry and every verified project entry."""
        return self._clean(chain((self.root / _GLOBAL_ENTRY,), self._project_entries()))

    def _clean(self, candidates: Iterable[Path]) -> Result[bool]:
        """Remove selected entries, leaving an absent root absent."""
        try:
            try:
                mode = self.root.stat().st_mode
            except FileNotFoundError:
                return Ok(False)
            if not stat.S_ISDIR(mode):
                return Err([errors.AccessFailed(path=self.root, reason="Cache root must be a directory.")])
            entries = [entry for entry in candidates if self._is_owned(entry)]
        except OSError as exc:
            return Err([errors.AccessFailed(path=self.root, reason=str(exc)).with_cause(exc)])

        for entry in entries:
            try:
                self._remove_entry(entry)
            except OSError as exc:
                return Err([errors.CleanupFailed(path=self.root, entry=entry, reason=str(exc)).with_cause(exc)])
        return Ok(bool(entries))
