"""FILE1 pass 2: the file provider the M engine reads files through.

The engine never touches the disk itself. A caller installs a provider for the duration of one evaluation
(``use_provider``); File.Contents, Folder.Files and Folder.Contents read through it. Without a provider every file
function raises the explicit engine gap. Paths are the Windows-style text the script wrote (for example
``\\\\Mac\\Home\\data\\f1``); the provider decides how that text maps to storage.

A provider implements:
  kind(path)     -> "file", "dir" or None (nothing there)
  read_file(path) -> bytes of a file
  list_dir(path)  -> list of dicts with name, is_dir, size, hidden, readonly, and the dates as ticks (ints, or None):
                     mtime (Date modified), btime (Date created), atime (Date accessed). Enumeration order is kept.
Dates and Hidden depend on the file system of the provider; the engine only reports what the provider gives.
"""

from __future__ import annotations

import contextlib
from typing import Iterator, Optional

from .values import MError


class FileProvider:
    """The interface a provider implements (see the module docstring). Subclasses override every method."""

    def kind(self, path: str) -> Optional[str]:
        raise NotImplementedError

    def read_file(self, path: str) -> bytes:
        raise NotImplementedError

    def read_head(self, path: str, count: int) -> bytes:
        """The first ``count`` bytes of a file, for content sniffing. It is not a delivery of the file's content:
        a provider that counts delivered bytes must not count it. Refused files raise MError."""
        return self.read_file(path)[:count]

    def list_dir(self, path: str) -> list:
        raise NotImplementedError


_stack: list = []


@contextlib.contextmanager
def use_provider(provider: FileProvider) -> Iterator[FileProvider]:
    """Install ``provider`` for the evaluation inside the ``with`` block."""
    _stack.append(provider)
    try:
        yield provider
    finally:
        _stack.pop()


def current(function_name: str) -> FileProvider:
    """The provider of the running evaluation; without one the function is an explicit engine gap."""
    if not _stack:
        raise MError("Expression.Error", f"The {function_name} function is not supported by this engine yet.")
    return _stack[-1]
