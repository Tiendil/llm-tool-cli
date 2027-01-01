import errno
import importlib.resources
import stat
from pathlib import Path

import pydantic
import tomli

from llm_tool_cli.config import errors, fields
from llm_tool_cli.core.result import Err, Ok, Result, unwrap_to_error
from llm_tool_cli.paths import (
    PathInput,
    ProjectConfigPath,
    ProjectRootPath,
    resolve_inside_project,
    resolve_project_root,
)


def _config_root(
    directory: Path, diagnostic: type[errors.DiscoveryFailed | errors.PathResolutionFailed], path: Path
) -> Result[ProjectRootPath]:
    """Report a root resolution failure against the configuration input that selected it."""
    root = resolve_project_root(directory)
    if root.is_err():
        (failure,) = root.unwrap_err()
        cause = failure.cause
        assert cause is not None
        return Err([diagnostic(path=path, reason=str(cause)).with_cause(cause)])
    return root


def _is_config_file(path: Path) -> bool:
    """Keep inspection errors visible so discovery cannot silently select a parent project."""
    try:
        return stat.S_ISREG(path.stat().st_mode)
    except OSError as error:
        if error.errno in (errno.ENOENT, errno.ENOTDIR, errno.ELOOP):
            return False
        raise


@unwrap_to_error
def find_config(filename: str, start_dir: Path) -> Result[ProjectConfigPath | None]:
    """Find the nearest file from the resolved start directory through its root.

    Follow file links and keep their local names. Skip directories and broken
    links. No match returns ``Ok(None)``. No matching file is read.
    """
    candidate = start_dir
    try:
        current = _config_root(start_dir, errors.DiscoveryFailed, start_dir).unwrap()
        for directory in (current, *current.parents):
            candidate = directory / filename
            candidate = resolve_inside_project(candidate, ProjectRootPath(directory)).unwrap()
            if _is_config_file(candidate):
                return Ok(ProjectConfigPath(candidate))
    except (OSError, RuntimeError) as exc:
        return Err([errors.DiscoveryFailed(path=candidate, reason=str(exc)).with_cause(exc)])
    return Ok(None)


@unwrap_to_error
def resolve_config_path(path: Path, cwd: Path) -> Result[ProjectConfigPath]:
    """Expand an explicit path's home marker, then resolve it against cwd.

    Resolve the containing directory as the project root and preserve the
    file name even when it is a link. Neither needs to exist.
    """
    candidate = path
    try:
        expanded = path.expanduser()
        candidate = expanded if expanded.is_absolute() else cwd / expanded
        root = _config_root(candidate.parent, errors.PathResolutionFailed, candidate).unwrap()
        return Ok(ProjectConfigPath(resolve_inside_project(root / candidate.name, root).unwrap()))
    except (OSError, RuntimeError) as exc:
        return Err([errors.PathResolutionFailed(path=candidate, reason=str(exc)).with_cause(exc)])


def resolve_init_config_path(
    filename: str, *, path: ProjectConfigPath | None = None, cwd: PathInput
) -> Result[ProjectConfigPath]:
    """Select and resolve a configuration target without upward discovery.

    An explicit path takes precedence over the filename under ``cwd``.
    Reuse ``resolve_config_path`` for home expansion, shared path validation, and
    unchanged failure propagation. No file is read or created, and neither the
    target nor its parent is required to exist.
    """
    return resolve_config_path(path if path is not None else Path(filename), cwd)


@unwrap_to_error
def locate_config(filename: str | None, *, path: Path | None = None, cwd: Path) -> Result[ProjectConfigPath]:
    """Select an explicit configuration path or discover the nearest file.

    Explicit paths use ``resolve_config_path`` without requiring an existing target
    or a default filename. Otherwise, search with ``find_config`` and return
    ``NotFound`` if the filename is missing or the search finds no match.
    Resolution and discovery failures propagate unchanged. No file is read.
    """
    if path is not None:
        return resolve_config_path(path, cwd)
    if filename is None:
        return Err([errors.NotFound(path=cwd, reason="No configuration path or default filename was supplied.")])

    config_path = find_config(filename, cwd).unwrap()
    if config_path is None:
        return Err([errors.NotFound(path=cwd, reason=f"{filename} was not found in this directory or its parents")])
    return Ok(config_path)


def read_toml(path: Path) -> Result[dict[str, object]]:
    """Read UTF-8 TOML 1.1 data without applying an application schema.

    Filesystem, UTF-8, and TOML failures return ``Unreadable``, ``InvalidEncoding``,
    and ``InvalidToml`` in error lists respectively. The supplied path is used without discovery
    or normalization. An empty document returns ``Ok({})``.
    """
    try:
        with path.open("rb") as stream:
            return Ok(tomli.load(stream))
    except OSError as exc:
        return Err([errors.Unreadable(path=path, reason=str(exc)).with_cause(exc)])
    except UnicodeDecodeError as exc:
        return Err([errors.InvalidEncoding(path=path, reason=str(exc)).with_cause(exc)])
    except tomli.TOMLDecodeError as exc:
        return Err([errors.InvalidToml(path=path, reason=str(exc)).with_cause(exc)])


@unwrap_to_error
def load_config[T: pydantic.BaseModel](path: Path, config_class: type[T]) -> Result[T]:
    """Read a TOML file and validate it using the caller's Pydantic model.

    Use the supplied path unchanged, without discovery or normalization.
    The model owns its schema, defaults, and validation rules. Read failures
    propagate as documented by ``read_toml``; Pydantic validation failures return
    ``Err([ValidationFailed(...)])`` with diagnostic text and the original exception cause.
    If the version is missing, the diagnostic points to ``skill migrations`` to identify the file format.
    For unsupported versions, it explains when to migrate the file or upgrade the tool.
    Unexpected model failures propagate unchanged.
    """
    raw = read_toml(path).unwrap()
    # Pydantic can skip the field validator when the file omits the version.
    missing_version = "version" not in raw and fields._has_version_field(config_class)
    try:
        return Ok(config_class.model_validate(raw))
    except pydantic.ValidationError as exc:
        return Err([_validation_error(path, exc, missing_version=missing_version).with_cause(exc)])


def _validation_error(
    path: Path, cause: pydantic.ValidationError, *, missing_version: bool
) -> errors.ValidationFailed:
    if cause.error_count() == 1:
        (detail,) = cause.errors()
        failure = detail.get("ctx", {}).get("error")
        if isinstance(failure, errors.ConfigValidationError):
            return failure.make_error(path, cause)

        if missing_version and detail["type"] == "missing" and detail["loc"] == ("version",):
            return errors.MissingVersion(path=path, reason=str(cause))
    return errors.ValidationFailed(path=path, reason=str(cause))


def create_config(path: ProjectConfigPath, text: str) -> Result[None]:
    """Create a starter from verbatim UTF-8 text, without overwriting any target.

    The parent must already exist. No discovery, path normalization, directory
    creation, or TOML validation occurs. Exclusive creation returns ``AlreadyExists``
    for an existing target, including a symlink. Encoding and other filesystem
    failures return ``Unwritable``. Failures are carried in error lists; success is
    ``Ok(None)``. Failed writes may leave a partial new file.
    """
    try:
        data = text.encode("utf-8")
        with path.open("xb") as stream:
            stream.write(data)
    except FileExistsError as exc:
        return Err([errors.AlreadyExists(path=path, reason=str(exc)).with_cause(exc)])
    except (OSError, UnicodeEncodeError) as exc:
        return Err([errors.Unwritable(path=path, reason=str(exc)).with_cause(exc)])
    return Ok(None)


def create_config_from_template(path: ProjectConfigPath, *, package: str, template: str) -> Result[None]:
    """Read a packaged UTF-8 starter and create it at the supplied target path.

    Read ``fixtures/<template>`` from ``package`` before attempting creation.
    Filesystem and decoding failures return ``Err([TemplateUnreadable(...)])``
    with the target path, template name, reason, and private original cause.
    Unexpected resource errors propagate. Otherwise, pass the loaded text to
    ``create_config`` and return its result unchanged, including write failures.
    No target selection, path resolution, or configuration validation occurs.
    """
    try:
        text = importlib.resources.files(package).joinpath("fixtures", template).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return Err([errors.TemplateUnreadable(path=path, template=template, reason=str(exc)).with_cause(exc)])
    return create_config(path, text)


@unwrap_to_error
def initialize_config(
    filename: str,
    *,
    package: str,
    template: str,
    cwd: PathInput,
    path: ProjectConfigPath | None = None,
) -> Result[ProjectConfigPath]:
    """Resolve an initialization target and create the selected packaged starter.

    Return the resolved path only after successful creation. Resolution, template
    reading, and creation failures propagate unchanged, stopping the sequence.
    No configuration loading, schema validation, or workspace construction occurs.
    """
    selected_path = resolve_init_config_path(filename, path=path, cwd=cwd).unwrap()
    create_config_from_template(selected_path, package=package, template=template).unwrap()
    return Ok(selected_path)
