"""Run a reader in a process of its own, within a time and an output limit.

For text or a file from an outside site: a parser can hang on it or use up the memory, and a
process can be killed where a thread cannot. What the reader reads, and what a failure means, stay
in the app.
"""

from __future__ import annotations

import contextlib
import io
import os
import resource
import selectors
import signal
import subprocess  # nosec B404: the app's own commands, no shell
import sys
import tempfile
import time
from pathlib import Path
from typing import IO, Mapping, Sequence

_CHUNK = 65_536


class Stopped(ValueError):
    """The child did not end well. The text is fixed words: never what the child wrote, the
    command or its environment. ``timed_out`` is True when it was the time limit."""

    def __init__(self, why: str, *, timed_out: bool = False) -> None:
        super().__init__(why)
        self.timed_out = timed_out


def _kill(child: subprocess.Popen[bytes]) -> None:
    """Kill the child and what it started: pypdf runs a decoder the PDF picks, with no time limit.
    Only before the child is waited for, while its process ID cannot belong to another."""
    if child.returncode is None:
        # Gone already, or (macOS) only the ended child is left in the group.
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(child.pid, signal.SIGKILL)


def _late() -> Stopped:
    return Stopped("the process reached its time limit", timed_out=True)


def _output(pipe: IO[bytes], limit: int, end: float) -> bytes:
    """All that comes through ``pipe``. It waits for the pipe and the clock together, so the limit
    holds even when something else keeps the pipe open after the child is gone."""
    out = io.BytesIO()
    with selectors.DefaultSelector() as ready:
        ready.register(pipe, selectors.EVENT_READ)
        while (left := end - time.monotonic()) > 0:
            if not ready.select(left):
                continue
            chunk = os.read(pipe.fileno(), min(_CHUNK, limit + 1 - out.tell()))
            if not chunk:
                return out.getvalue()
            out.write(chunk)
            if out.tell() > limit:
                raise Stopped("the process reached its output limit")
    raise _late()


def run(
    args: Sequence[str],
    data: bytes = b"",
    *,
    seconds: float,
    limit: int,
    env: Mapping[str, str] | None = None,
    cwd: str | Path | None = None,
) -> bytes:
    """What the command ``args`` wrote to stdout, given ``data`` on stdin.

    ``Stopped`` when it took ``seconds`` or longer, wrote more than ``limit`` bytes, or ended with
    an exit code or a signal. ``OSError`` when it could not be started, which says nothing about
    ``data``. The child starts with the variables in ``env`` and none of the app's own; what it
    writes to stderr is dropped. It is waited for on every way out, and killed first, with the
    processes in its group, unless it has ended. It must still not start processes: one in a
    session of its own, or left behind by a child that ended, is not killed.

    The child has the app's user, files and network. This contains a parser that hangs or crashes;
    it is not a sandbox against one that has been taken over."""
    end = time.monotonic() + seconds
    with contextlib.ExitStack() as held:
        stdin: int | IO[bytes] = subprocess.DEVNULL
        if data:  # from a file: a pipe for this too could block both sides
            stdin = held.enter_context(tempfile.TemporaryFile())
            stdin.write(data)
            stdin.seek(0)
        try:
            child = held.enter_context(
                subprocess.Popen(  # nosec B603
                    args,
                    stdin=stdin,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    env=dict(env or {}),
                    cwd=cwd,
                    start_new_session=True,  # a process group of its own, for _kill
                )
            )
        except OSError as e:  # its text has the command or the folder
            raise OSError(e.errno, "the process could not be started") from None
        held.callback(_kill, child)  # before the wait that leaving Popen's own context does
        assert child.stdout is not None  # nosec B101: PIPE was asked for
        out = _output(child.stdout, limit, end)
        with contextlib.suppress(subprocess.TimeoutExpired):  # its text has the command
            child.wait(max(0.0, end - time.monotonic()))
        if child.returncode is None or time.monotonic() >= end:
            raise _late()
        if child.returncode:
            raise Stopped("the process ended with an error")
        return out


def limit_memory(size: int) -> None:
    """Called by the child on itself, before it reads: cap the memory it may map at ``size``
    bytes, or at a lower limit it already has. Does nothing outside Linux: macOS, where the apps
    are only developed, does not enforce it."""
    if sys.platform != "linux":
        return
    inherited = resource.getrlimit(resource.RLIMIT_AS)
    size = min([size] + [n for n in inherited if n != resource.RLIM_INFINITY])
    resource.setrlimit(resource.RLIMIT_AS, (size, size))
