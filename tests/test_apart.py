"""``apart.run`` against real child processes: what comes back, each limit, and nothing left."""

import errno
import fcntl
import os
import signal
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

import pytest
from fieldkit import apart

ROOT = Path(apart.__file__).parents[1]
LINUX = pytest.mark.skipif(sys.platform != "linux", reason="only Linux enforces the limit")
MB = 1024**2


@pytest.fixture(autouse=True)
def _cannot_hang():
    def stop(*_):
        raise RuntimeError("the test took too long")

    before = signal.signal(signal.SIGALRM, stop)
    signal.alarm(60)
    yield
    signal.alarm(0)
    signal.signal(signal.SIGALRM, before)


@pytest.fixture(name="started", autouse=True)
def _nothing_left(monkeypatch, tmp_path):
    """Every child of a test. After it each one is dead and waited for, its pipe is closed, and
    no temporary file is there."""
    children = []

    class Recorded(subprocess.Popen):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            children.append(self)

    monkeypatch.setattr(apart.subprocess, "Popen", Recorded)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    yield children
    for child in children:
        assert child.returncode is not None and child.stdout.closed
        with pytest.raises(ProcessLookupError):  # one nobody waited for would still be there
            os.kill(child.pid, 0)
    assert not list(tmp_path.iterdir())


def python(code, data=b"", *, seconds=40.0, limit=1000, **more):
    return apart.run([sys.executable, "-c", code], data, seconds=seconds, limit=limit, **more)


def test_the_output_comes_back():
    assert python("print('read', end='')") == b"read"
    assert python("pass") == b""
    upper = "import sys; sys.stdout.write(sys.stdin.read().upper())"
    assert python(upper, b"mill lane") == b"MILL LANE"
    assert python(upper) == b""  # no data is an empty stdin, not the app's own


def test_stderr_is_dropped(capfd):
    assert python("import sys; sys.stderr.write('x' * 200_000); print('ok')") == b"ok\n"
    assert capfd.readouterr() == ("", "")


def test_it_runs_in_the_folder_it_is_given(tmp_path_factory):
    folder = tmp_path_factory.mktemp("stage").resolve()
    assert python("import os; print(os.getcwd(), end='')", cwd=folder) == os.fsencode(folder)


def test_the_child_sees_none_of_the_apps_environment(monkeypatch):
    monkeypatch.setenv("APP_TOKEN", "hunter2")
    names = "import os; print(*os.environ)"
    # Python itself sets the first at start-up, macOS the second.
    own = {b"LC_CTYPE", b"__CF_USER_TEXT_ENCODING"}
    assert not set(python(names).split()) - own
    assert set(python(names, env={"LANG": "C.UTF-8"}).split()) - own == {b"LANG"}


READY = "open('ready', 'w').close()"


def stopped_once_ready(folder, code):
    """The ``Stopped`` of a child that reached its time limit after it wrote ``ready``. A busy
    machine may not get it that far in a short time, so then it is given longer."""
    for seconds in (0.5, 2, 8, 24):
        began = time.monotonic()
        with pytest.raises(apart.Stopped, match="time limit") as stopped:
            python(code, seconds=seconds, cwd=folder)
        assert time.monotonic() - began < seconds + 15  # far under the child's 60
        if (folder / "ready").exists():
            return stopped.value
    raise AssertionError("the child was never ready")


@pytest.mark.parametrize(
    "code",
    [
        f"import time; {READY}; time.sleep(60)",
        "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN);"
        f"{READY}; time.sleep(60)",
        f"import os, time; os.close(1); {READY}; time.sleep(60)",
        f"import time; print('hunter2', flush=True); {READY}; time.sleep(60)",
    ],
    ids=["sleeps", "ignores SIGTERM", "closes its output", "stops halfway"],
)
def test_the_time_limit(started, tmp_path_factory, code):
    assert stopped_once_ready(tmp_path_factory.mktemp("child"), code).timed_out
    assert started[-1].returncode == -signal.SIGKILL


def test_no_time_left_is_the_time_limit():
    with pytest.raises(apart.Stopped, match="time limit"):
        python("print('ok')", seconds=0)


class Clock:
    """The clock ``apart`` reads, which a test can move on."""

    def __init__(self, monkeypatch):
        self.ahead = 0.0
        monkeypatch.setattr(apart, "time", self)

    def monotonic(self):
        return time.monotonic() + self.ahead


def test_a_late_result_is_refused(started, monkeypatch):
    clock, output = Clock(monkeypatch), apart._output  # pylint: disable=protected-access

    def slow(*args):
        out = output(*args)
        assert out == b"ok\n" and started[0].wait() == 0  # a good answer, and a good exit
        clock.ahead = 1000
        return out

    monkeypatch.setattr(apart, "_output", slow)
    with pytest.raises(apart.Stopped, match="time limit"):
        python("print('ok')")


def test_the_time_to_start_the_child_counts(monkeypatch):
    clock, popen = Clock(monkeypatch), subprocess.Popen

    def slow(*args, **kwargs):
        child = popen(*args, **kwargs)  # pylint: disable=consider-using-with
        clock.ahead = 1000
        return child

    monkeypatch.setattr(apart.subprocess, "Popen", slow)
    with pytest.raises(apart.Stopped, match="time limit"):
        python("print('ok')")


def test_a_file_open_in_the_app_is_not_open_in_the_child():
    code = "import os, sys\ntry: os.fstat({})\nexcept OSError: print('closed')"
    with open(os.devnull, "rb") as file:
        # A high number, which Python does not take for itself in the child.
        number = fcntl.fcntl(file.fileno(), fcntl.F_DUPFD, 100)
    try:
        os.set_inheritable(number, True)
        assert python(code.format(number)) == b"closed\n"
    finally:
        os.close(number)


def other(then, **popen):
    """A child that starts a process which says it is ready and sleeps, and then does ``then``.
    That process holds a lock on ``alive`` for as long as it runs."""
    code = (
        "import fcntl, os, time\n"
        "alive = open('alive', 'w')\n"
        "fcntl.flock(alive, fcntl.LOCK_EX)\n"
        "with open('starting', 'w') as f: f.write(str(os.getpid()))\n"
        "os.rename('starting', 'ready')\n"
        "time.sleep(60)\n"
    )
    return (
        "import os, subprocess, sys, time\n"
        f"subprocess.Popen([sys.executable, '-c', {code!r}], **{popen!r})\n"
        f"{then}\n"
    )


def gone(folder):
    """Whether the process ``other`` started has ended. Its ID could not say: in a container
    nobody may wait for it."""
    with open(folder / "alive", "w", encoding="utf-8") as alive:
        for _ in range(100):
            try:
                fcntl.flock(alive, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return True
            except BlockingIOError:
                time.sleep(0.1)
    return False


WAIT = "while not os.path.exists('ready'): time.sleep(0.01)\n"


@pytest.mark.parametrize("then", ["time.sleep(60)", "pass"], ids=["child runs", "child ended"])
def test_the_time_limit_ends_what_the_child_started(tmp_path_factory, then):
    folder = tmp_path_factory.mktemp("other")
    stopped_once_ready(folder, other(then))
    assert gone(folder)


def test_the_output_limit_ends_what_the_child_started(tmp_path_factory):
    folder = tmp_path_factory.mktemp("other")
    with pytest.raises(apart.Stopped, match="output limit"):
        python(other(WAIT + "while True: print('x' * 1000)"), cwd=folder)
    assert gone(folder)


def test_an_error_in_the_app_ends_what_the_child_started(tmp_path_factory, monkeypatch):
    folder = tmp_path_factory.mktemp("other")

    def broken(*_):
        while not (folder / "ready").exists():
            time.sleep(0.01)
        raise RuntimeError("the read failed")

    monkeypatch.setattr(apart, "_output", broken)
    with pytest.raises(RuntimeError, match="the read failed"):
        python(other("time.sleep(60)"), cwd=folder)
    assert gone(folder)


def test_the_time_limit_holds_when_a_process_that_got_away_keeps_the_pipe(tmp_path_factory):
    """One in a session of its own is not killed, and holds stdout: the test ends it."""
    folder = tmp_path_factory.mktemp("other")
    stopped_once_ready(folder, other("pass", start_new_session=True))
    os.kill(int((folder / "ready").read_text(encoding="utf-8")), signal.SIGKILL)
    assert gone(folder)


def test_the_output_limit(started):
    assert python("print('x' * 1000, end='')") == b"x" * 1000
    with pytest.raises(apart.Stopped, match="output limit") as stopped:
        python("print('x' * 1001, end='')")
    assert not stopped.value.timed_out
    with pytest.raises(apart.Stopped, match="output limit"):
        python("while True: print('x' * 1000)", limit=MB)
    assert started[-1].returncode  # stopped, not waited out
    assert python("pass", limit=0) == b""  # a child that answers in files
    with pytest.raises(apart.Stopped, match="output limit"):
        python("print()", limit=0)


@pytest.mark.parametrize(
    "code",
    ["raise SystemExit(3)", "raise MemoryError", "import os; os.kill(os.getpid(), 9)"],
)
def test_a_bad_exit(code):
    with pytest.raises(apart.Stopped, match="ended with an error") as stopped:
        python("print('half', flush=True)\n" + code)
    assert not stopped.value.timed_out


def test_input_larger_than_a_pipe():
    data = os.urandom(4 * MB)
    echo = "import shutil, sys; shutil.copyfileobj(sys.stdin.buffer, sys.stdout.buffer)"
    assert python(echo, data, limit=len(data)) == data


def test_a_child_that_never_reads_its_input():
    assert python("print('ok')", b"x" * 4 * MB) == b"ok\n"
    with pytest.raises(apart.Stopped, match="time limit"):
        python("import time; time.sleep(60)", b"x" * 4 * MB, seconds=0.5)


@pytest.mark.parametrize(
    "then", ["raise SystemExit(1)", "import time; time.sleep(60)", "print('x' * 2000)"]
)
def test_a_failure_says_nothing_of_the_child(then):
    code = f"import sys\nprint('hunter2', flush=True)\nsys.stderr.write('hunter2')\n{then}"
    with pytest.raises(apart.Stopped) as stopped:
        python(code, b"hunter2", seconds=1, env={"TOKEN": "hunter2"})
    shown = "".join(traceback.format_exception_only(stopped.value)) + repr(vars(stopped.value))
    assert "hunter2" not in shown and sys.executable not in shown
    error = stopped.value
    assert error.__cause__ is None and error.__context__ is None  # a traceback would print them


def test_a_command_that_cannot_start_is_not_a_stopped_one(started):
    for args, more in (["/missing/hunter2"], {}), ([sys.executable], {"cwd": "/missing/hunter2"}):
        with pytest.raises(FileNotFoundError) as failed:
            apart.run(args, b"x", seconds=5, limit=10, **more)
        assert failed.value.errno == errno.ENOENT
        assert "hunter2" not in "".join(traceback.format_exception(failed.value))
    assert not started


def test_an_error_in_the_app_leaves_no_child(started, monkeypatch):
    def broken(*_):
        raise RuntimeError("the read failed")

    monkeypatch.setattr(apart, "_output", broken)
    with pytest.raises(RuntimeError):
        python("import time; time.sleep(60)", b"x")
    assert started[0].returncode == -signal.SIGKILL


def limited(code, size=256 * MB):
    return python(f"from fieldkit import apart\n{code.format(size=size)}", cwd=ROOT)


@LINUX
def test_the_memory_limit_stops_a_child():
    assert limited("apart.limit_memory({size}); bytearray({size} // 8); print('ok')") == b"ok\n"
    with pytest.raises(apart.Stopped, match="ended with an error"):
        limited("apart.limit_memory({size}); bytearray({size})")


@LINUX
@pytest.mark.parametrize("hard", ["low", "resource.RLIM_INFINITY"])
def test_the_memory_limit_never_raises_a_lower_one(hard):
    code = (
        "import resource\n"
        "low = {size} // 2\n"
        f"resource.setrlimit(resource.RLIMIT_AS, (low, {hard}))\n"
        "apart.limit_memory({size})\n"
        "print(resource.getrlimit(resource.RLIMIT_AS) == (low, low))"
    )
    assert limited(code) == b"True\n"


@pytest.mark.skipif(sys.platform == "linux", reason="Linux sets the limit")
def test_the_memory_limit_does_nothing_elsewhere():
    assert limited("apart.limit_memory(1); print('ok')") == b"ok\n"
