"""Filesystem-independent glob patterns and named captures."""

import fnmatch
import posixpath
import re
from typing import NamedTuple, Never, Self

from llm_tool_cli.core.result import Err, Ok, Result, unwrap_to_error
from llm_tool_cli.paths.errors import InvalidGlobPattern, InvalidProjectPath
from llm_tool_cli.paths.normalization import ProjectPathId, normalize_project_path_id

_RECURSIVE_WILDCARD = ".*"


class _GlobToken(NamedTuple):
    expression: str
    capture: str | None = None

    def as_regex(self, *, include_captures: bool) -> str:
        if include_captures and self.capture is not None:
            return f"(?P<{self.capture}>{self.expression})"
        return self.expression


class _GlobPart(NamedTuple):
    tokens: tuple[_GlobToken, ...]
    literal: bool

    @property
    def recursive(self) -> bool:
        return any(token.expression == _RECURSIVE_WILDCARD for token in self.tokens)


class BaseGlobPattern:
    """An immutable glob with its text and validated syntax."""

    __slots__ = ("_text", "_parts", "_matcher")

    _text: str
    _parts: tuple[_GlobPart, ...]
    _matcher: re.Pattern[str]

    def __init__(self, text: str, *, _parts: tuple[_GlobPart, ...], _matcher: re.Pattern[str]) -> None:
        object.__setattr__(self, "_text", text)
        object.__setattr__(self, "_parts", _parts)
        object.__setattr__(self, "_matcher", _matcher)

    def __setattr__(self, name: str, value: object) -> Never:
        raise AttributeError(f"{type(self).__name__} is immutable.")

    def __delattr__(self, name: str) -> Never:
        raise AttributeError(f"{type(self).__name__} is immutable.")

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, BaseGlobPattern) or type(self) is not type(other):
            return NotImplemented
        return self.text == other.text

    def __hash__(self) -> int:
        return hash((type(self), self.text))

    @classmethod
    @unwrap_to_error
    def _from_text(cls, text: str, *, matching_text: str, input_text: str | None = None) -> Result[Self]:
        original = text if input_text is None else input_text
        parts = _parse_parts(matching_text, input_text=original).unwrap()
        try:
            matcher = _compile_parts(parts)
        except re.error as error:
            return Err([InvalidGlobPattern(pattern=original, reason=str(error)).with_cause(error)])
        return Ok(cls(text, _parts=parts, _matcher=matcher))

    @property
    def text(self) -> str:
        """The spelling supplied to parsing or produced by normalization."""
        return self._text

    @property
    def capture_names(self) -> frozenset[str]:
        """The capture names declared by this pattern."""
        return frozenset(self._matcher.groupindex)

    def matcher(self, *, include_captures: bool = True) -> re.Pattern[str]:
        """Return the compiled matcher for the pattern.

        Disabling captures preserves the accepted paths and omits capture output.
        """
        if include_captures:
            return self._matcher
        return _compile_parts(self._parts, include_captures=False)

    def _match(self, text: str) -> dict[str, str] | None:
        match = self._matcher.fullmatch(text)
        return {name: value or "" for name, value in match.groupdict().items()} if match else None


class FileGlobPattern(BaseGlobPattern):
    """A glob for ordinary path text."""

    __slots__ = ()

    @classmethod
    def parse(cls, text: str) -> Result[Self]:
        """Validate glob syntax and retain its supplied spelling."""
        return cls._from_text(text, matching_text=text)

    def normalize(self) -> Self:
        """Normalize components lexically using POSIX path rules."""
        text = posixpath.normpath(self.text)
        return self if text == self.text else self.parse(text).unwrap()

    def match(self, path: str) -> dict[str, str] | None:
        """Match the entire path text and return captures on success."""
        return self._match(path)


class ProjectGlobPattern(BaseGlobPattern):
    """A normalized, root-anchored glob for canonical project identifiers.

    The compiled matcher operates on the relative part of an identifier.
    """

    __slots__ = ()

    @classmethod
    @unwrap_to_error
    def parse(cls, text: str) -> Result[Self]:
        """Normalize and validate a project-relative or root-anchored glob."""
        if not text or text.startswith(("/", "~")):
            return Err([InvalidProjectPath(path=text)])

        anchored = text if text.startswith("@") else "@/" + text.rstrip("/")
        normalized = normalize_project_path_id(anchored).map_err(lambda _: [InvalidProjectPath(path=text)]).unwrap()
        return cls._from_normalized(normalized, input_text=text)

    @classmethod
    def _from_normalized(cls, text: ProjectPathId, *, input_text: str) -> Result[Self]:
        return cls._from_text(text, matching_text=text.removeprefix("@/"), input_text=input_text)

    def match(self, path: ProjectPathId) -> dict[str, str] | None:
        """Match a canonical project identifier and return captures on success."""
        return self._match(path.removeprefix("@/"))


def _parse_parts(pattern: str, *, input_text: str) -> Result[tuple[_GlobPart, ...]]:  # noqa: CCR001
    """Parse wildcard tokens without consulting the filesystem."""
    parts: list[_GlobPart] = []
    tokens: list[_GlobToken] = []
    literal = True
    index = 0
    while index < len(pattern):
        character = pattern[index]
        if character == "/":
            parts.append(_GlobPart(tuple(tokens), literal))
            tokens = []
            literal = True
            index += 1
            continue

        if character == "[":
            end = index + 1
            if end < len(pattern) and pattern[end] == "!":
                end += 1
            if end < len(pattern) and pattern[end] == "]":
                end += 1
            end = pattern.find("]", end)
            if end != -1 and "/" not in pattern[index : end + 1]:
                # Delegate character-class rules (including escaping and invalid
                # ranges) to fnmatch, removing its whole-string wrapper.
                translated = fnmatch.translate(pattern[index : end + 1])
                tokens.append(_GlobToken("(?!/)" + translated[4:-3]))
                literal = False
                index = end + 1
                continue

        if character == "{" and pattern[index + 1 : index + 2] == "*":
            end = pattern.find("}", index)
            if end == -1:
                return Err([InvalidGlobPattern(pattern=input_text, reason="unclosed capture")])
            token = pattern[index + 1 : end]
            wildcard = "**" if token.startswith("**") else "*"
            name = token[len(wildcard) :]
            if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) is None:
                return Err([InvalidGlobPattern(pattern=input_text, reason=f"invalid capture name `{name}`")])
            expression = _RECURSIVE_WILDCARD if wildcard == "**" else "[^/]*"
            tokens.append(_GlobToken(expression, name))
            literal = False
            index = end + 1
            continue

        if pattern[index : index + 2] == "**":
            tokens.append(_GlobToken(_RECURSIVE_WILDCARD))
            literal = False
            index += 2
            continue

        expression = "[^/]*" if character == "*" else "[^/]" if character == "?" else re.escape(character)
        tokens.append(_GlobToken(expression))
        literal = literal and character not in "*?"
        index += 1

    if pattern:
        parts.append(_GlobPart(tuple(tokens), literal))
    return Ok(tuple(parts))


def _compile_parts(parts: tuple[_GlobPart, ...], *, include_captures: bool = True) -> re.Pattern[str]:
    regex: list[str] = []
    for index, part in enumerate(parts):
        regex.extend(token.as_regex(include_captures=include_captures) for token in part.tokens)
        if index + 1 == len(parts):
            break
        if part.tokens and part.tokens[-1].expression == _RECURSIVE_WILDCARD:
            # A recursive wildcard followed by a separator can match zero directories.
            regex[-1] = f"(?:{regex[-1]}/)?"
        else:
            regex.append("/")
    return re.compile("".join(regex), re.DOTALL)
