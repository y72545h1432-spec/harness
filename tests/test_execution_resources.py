from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from harness.execution import resources
from harness.execution.resources import (
    OutputLineTooLong,
    check_ram_admission,
    get_memory_status,
    run_in_job_object,
    stream_in_job_object,
)


def test_memory_status_and_admission_thresholds() -> None:
    stat = get_memory_status()
    assert stat.total_gb >= 0.0
    assert check_ram_admission(3.2, parallel=False).allowed is True
    # DEC-055: el segundo escritor entra con el mismo piso de 1,5 GB (A5 midió 2,21 GB libres sanos con 3 sesiones)
    assert check_ram_admission(2.2, parallel=True).allowed is True
    assert check_ram_admission(1.4, parallel=True).allowed is False
    assert check_ram_admission(1.0, parallel=False).allowed is False
    assert check_ram_admission(4.5, parallel=True).allowed is True
    # un umbral de paralelo explícito más alto sigue degradando
    assert check_ram_admission(3.2, parallel=True, parallel_min_free_gb=4.0).allowed is False


def test_memory_is_known_on_windows_and_linux() -> None:
    if sys.platform == "win32" or sys.platform.startswith("linux"):
        stat = get_memory_status()
        assert stat.total_gb > 0 and stat.free_gb is not None and 0 < stat.free_gb <= stat.total_gb


@pytest.mark.parametrize("meminfo", [None, "", "MemTotal: 0 kB\n", "MemTotal: 16000000 kB\n"])
def test_memory_that_cannot_be_read_is_unknown_not_zero(tmp_path: Path, monkeypatch, meminfo) -> None:
    """En macOS no hay `/proc/meminfo`: un 0 se leía como un equipo sin memoria y frenaba todo."""
    file = tmp_path / "meminfo"
    if meminfo is not None:
        file.write_text(meminfo, encoding="utf-8")
    monkeypatch.setattr(resources, "MEMINFO", file)
    monkeypatch.delattr(resources.ctypes, "windll", raising=False)
    stat = get_memory_status()
    assert (stat.total_gb, stat.free_gb, stat.commit_pct) == (None, None, None)
    for parallel in (False, True):
        decision = check_ram_admission(stat.free_gb, parallel=parallel)
        assert decision.allowed and "unknown" in decision.reason and decision.free_gb is None


def test_memory_from_meminfo(tmp_path: Path, monkeypatch) -> None:
    file = tmp_path / "meminfo"
    file.write_text("MemTotal: 16777216 kB\nMemFree: 1 kB\nMemAvailable: 4194304 kB\n", encoding="utf-8")
    monkeypatch.setattr(resources, "MEMINFO", file)
    monkeypatch.delattr(resources.ctypes, "windll", raising=False)
    stat = get_memory_status()
    assert (stat.total_gb, stat.free_gb, stat.commit_pct) == (16.0, 4.0, 75.0)


def test_run_in_job_object_success_and_timeout() -> None:
    ok_proc = run_in_job_object([sys.executable, "-c", "print('job-ok')"], timeout_s=5.0)
    assert ok_proc.returncode == 0
    assert "job-ok" in ok_proc.stdout

    with pytest.raises(subprocess.TimeoutExpired):
        run_in_job_object(
            [sys.executable, "-c", "import time; time.sleep(10)"],
            timeout_s=0.3,
        )


# --- stream_in_job_object ---------------------------------------------------------------------------------------------

def _child(tmp_path: Path, code: str, data: bytes = b"") -> tuple[list[str], Path]:
    stdin_file = tmp_path / "stdin.bin"
    stdin_file.write_bytes(data)
    return [sys.executable, "-u", "-c", code], stdin_file


def test_stream_passes_stdin_byte_by_byte_and_each_line(tmp_path: Path) -> None:
    data = b"a\nb\r\n\xff\x00"
    cmd, stdin_file = _child(tmp_path, "import sys; print(sys.stdin.buffer.read().hex()); print('two'); "
                                       "sys.stderr.write('warned'); sys.exit(7)", data)
    lines: list[str] = []
    code, err = stream_in_job_object(cmd, stdin_file=stdin_file, on_line=lines.append, timeout_s=30)
    assert (code, err) == (7, "warned")
    assert [ln.strip() for ln in lines] == [data.hex(), "two"]


_GRANDCHILD = ("import subprocess, sys, time; "
               "subprocess.Popen([sys.executable, '-c', \"import time; time.sleep(3); open(r'{mark}', 'w').close()\"]); "
               "print('ready'); time.sleep(60)")


def test_stream_kills_the_whole_tree_when_on_line_raises(tmp_path: Path) -> None:
    mark = tmp_path / "survived"
    cmd, stdin_file = _child(tmp_path, _GRANDCHILD.format(mark=mark.as_posix()))

    def _refuse(_line: str) -> None:
        raise ValueError("stop")

    start = time.monotonic()
    with pytest.raises(ValueError, match="stop"):
        stream_in_job_object(cmd, stdin_file=stdin_file, on_line=_refuse, timeout_s=60)
    assert time.monotonic() - start < 30
    time.sleep(4)
    assert not mark.exists()


def test_stream_stops_a_line_without_end(tmp_path: Path) -> None:
    cmd, stdin_file = _child(tmp_path, "import sys, time\nfor _ in range(200): sys.stdout.write('x' * 65536)\ntime.sleep(60)")
    lines: list[str] = []
    with pytest.raises(OutputLineTooLong):
        stream_in_job_object(cmd, stdin_file=stdin_file, on_line=lines.append, timeout_s=20, max_line_bytes=1_000_000)
    assert lines == []


def test_stream_gives_a_line_of_exactly_the_cap(tmp_path: Path) -> None:
    cmd, stdin_file = _child(tmp_path, "import sys; sys.stdout.buffer.write(b'x' * 99 + b'\\n' + b'y' * 100)")
    lines: list[str] = []
    stream_in_job_object(cmd, stdin_file=stdin_file, on_line=lines.append, timeout_s=30, max_line_bytes=100)
    assert lines == ["x" * 99 + "\n", "y" * 100]


def test_stream_kills_the_whole_tree_on_timeout(tmp_path: Path) -> None:
    mark = tmp_path / "survived"
    cmd, stdin_file = _child(tmp_path, _GRANDCHILD.format(mark=mark.as_posix()))
    with pytest.raises(subprocess.TimeoutExpired):
        stream_in_job_object(cmd, stdin_file=stdin_file, on_line=lambda _line: None, timeout_s=1.5)
    time.sleep(4)
    assert not mark.exists()


# --- nada corre antes de estar en el Job Object -----------------------------------------------------------------------

def _run_either(runner: str, cmd: list[str], tmp_path: Path, timeout_s: float) -> None:
    if runner == "run":
        run_in_job_object(cmd, timeout_s=timeout_s)
    else:
        stdin_file = tmp_path / "stdin.bin"
        stdin_file.touch()
        stream_in_job_object(cmd, stdin_file=stdin_file, on_line=lambda _line: None, timeout_s=timeout_s)


def _cmd_with_a_slow_child(tmp_path: Path, mark: Path) -> list[str]:
    child = tmp_path / "child.py"
    child.write_text("import sys, time\ntime.sleep(2.5)\nopen(sys.argv[1], 'w').close()\n", encoding="utf-8")
    script = tmp_path / "tool.cmd"
    script.write_text(f'@start "" /b "{sys.executable}" "{child}" "{mark}"\n@ping -n 20 127.0.0.1 >nul\n', encoding="utf-8")
    return [str(script)]


@pytest.mark.skipif(os.name != "nt", reason="Job Objects are from Windows")
@pytest.mark.parametrize("runner", ["run", "stream"])
def test_a_child_born_at_once_dies_with_the_tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, runner: str) -> None:
    """`claude` puede ser un `.cmd`, que lanza a su hijo en milisegundos: con el equipo cargado, nacía antes de que el
    `.cmd` entrara en el Job Object y quedaba vivo, con la salida abierta."""
    class SlowToReturn(subprocess.Popen):
        def __init__(self, *args, **kwargs) -> None:
            super().__init__(*args, **kwargs)
            time.sleep(0.5)

    mark = tmp_path / "survived"
    monkeypatch.setattr(resources.subprocess, "Popen", SlowToReturn)
    start = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        _run_either(runner, _cmd_with_a_slow_child(tmp_path, mark), tmp_path, 1.0)
    assert time.monotonic() - start < 10
    time.sleep(3.5)
    assert not mark.exists()


@pytest.mark.skipif(os.name != "nt", reason="Job Objects are from Windows")
@pytest.mark.parametrize("runner", ["run", "stream"])
def test_a_process_that_cannot_enter_the_job_never_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, runner: str) -> None:
    mark = tmp_path / "ran"
    monkeypatch.setattr(resources, "_kill_on_close_job", lambda _k32: 0xDEAD0)
    with pytest.raises(OSError, match="Job Object"):
        _run_either(runner, [sys.executable, "-c", f"open(r'{mark}', 'w').close()"], tmp_path, 10)
    time.sleep(1)
    assert not mark.exists()
