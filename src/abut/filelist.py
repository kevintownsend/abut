"""Read file lists (`.f` files), which name the sources of a design.

Most simulators and synthesis tools have them. This reads what they have in common, and
rejects the options of a single tool.
"""

import os
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from .errors import AbutError


@dataclass
class Sources:
    """What a design is read from."""

    files: list[Path] = field(default_factory=list)
    include_dirs: list[Path] = field(default_factory=list)
    defines: list[str] = field(default_factory=list)  # `NAME` or `NAME=VALUE`
    # Modules that `files` do not have are looked for in these.
    library_files: list[Path] = field(default_factory=list)
    library_dirs: list[Path] = field(default_factory=list)  # one module in each file
    library_extensions: list[str] = field(default_factory=list)  # besides `.v` and `.sv`


# A comment only starts where a word could, so that `a//b.sv` and `rtl/*.sv` are not cut off.
_TOKEN = re.compile(
    r"""\s+ | \\\r?\n | //[^\n]* | \#[^\n]* | /\*.*?\*/
      | (?P<word> (?!/\*) (?: "(?:\\.|[^"\\])*" | \\[^\r\n] | [^\s"\\] )+ )""",
    re.VERBOSE | re.DOTALL)
# What is replaced in a word: quotes, escaped characters and variables.
_SPECIAL = re.compile(r'"|\\(.)|\$(?:(\w+)|\{(\w+)\}|\((\w+)\))', re.DOTALL)


def read_file_list(path: Path, relative: bool = False, into: Sources | None = None) -> Sources:
    """Read a file list and the lists it names.

    The paths in it are relative to the current directory or, with `relative`, to the directory
    of the list. It adds to `into`, if that is given.
    """
    sources = Sources() if into is None else into
    _read(path, path.parent if relative else Path(), sources, ())
    return sources


def _read(path: Path, base: Path, sources: Sources, outer: tuple[Path, ...]) -> None:
    if path.resolve() in outer:
        raise AbutError(f"file list {path} includes itself")
    try:
        text = path.read_text()
    except (OSError, UnicodeDecodeError) as e:
        reason = e.strerror if isinstance(e, OSError) else "it is not a text file"
        raise AbutError(f"cannot read file list {path}: {reason}") from None
    words = _words(path, text)
    for place, word in words:
        if word.startswith("+"):
            name, *values = word[1:].split("+")
            values = [v for v in values if v]
            if name == "incdir":
                sources.include_dirs += _directories(base, values)
            elif name == "define":
                sources.defines += values
            elif name == "libext":
                sources.library_extensions += values
            else:
                raise _unknown(place, word)
        elif word in ("-f", "-F"):
            inner = base / _value(words, place, word)
            _read(inner, inner.parent if word == "-F" else base, sources,
                  (*outer, path.resolve()))
        elif word == "-v":
            sources.library_files.append(_existing(base / _value(words, place, word), place))
        elif word == "-y":
            sources.library_dirs += _directories(base, [_value(words, place, word)])
        elif word.startswith("-I"):
            sources.include_dirs += _directories(base, [word[2:] or _value(words, place, word)])
        elif word.startswith("-D"):
            sources.defines.append(word[2:] or _value(words, place, word))
        elif word.startswith("-"):
            raise _unknown(place, word)
        else:
            sources.files.append(_existing(base / word, place))


def _value(words: Iterator[tuple[str, str]], place: str, option: str) -> str:
    """The word after an option."""
    found = next(words, None)
    if found is None:
        raise AbutError(f"{place}: `{option}` needs a value")
    return found[1]


def _directories(base: Path, names: list[str]) -> list[Path]:
    """Those that exist. Lists often name others too, and other tools do not mind."""
    return [base / name for name in names if (base / name).is_dir()]


def _words(path: Path, text: str) -> Iterator[tuple[str, str]]:
    """Each word of a list, with its place as `file:line`."""
    at, line = 0, 1
    while at < len(text):
        place = f"{path}:{line}"
        token = _TOKEN.match(text, at)
        if token is None:
            raise AbutError(f"{place}: a quote or a comment has no end")
        at = token.end()
        line += token[0].count("\n")
        if token["word"]:
            yield place, _SPECIAL.sub(lambda m, place=place: _replaced(m, place), token["word"])


def _replaced(special: re.Match[str], place: str) -> str:
    escaped, *names = special.groups()
    if escaped is not None:
        return escaped
    name = next(filter(None, names), None)
    if name is None:
        return ""  # a quote
    if name not in os.environ:
        raise AbutError(f"{place}: the environment variable {name} is not set")
    return os.environ[name]


def _existing(path: Path, place: str) -> Path:
    if not path.is_file():
        raise AbutError(f"{place}: no such file: {path}")
    return path


def _unknown(place: str, word: str) -> AbutError:
    return AbutError(
        f"{place}: abut does not know `{word}`. File lists can have files, +incdir+, +define+, "
        "+libext+, -I, -D, -v, -y, -f and -F; keep the options of other tools in a list of "
        "their own")
