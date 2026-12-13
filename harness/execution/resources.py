"""Control de recursos Windows: memoria libre, admisión y Job Objects anti-zombis."""

from __future__ import annotations

import ctypes
import os
import signal
import subprocess
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping, Sequence


# Un evento de `claude` lleva como mucho un informe entero; más que esto es una salida rota, y sin tope llenaría la RAM.
MAX_LINE_BYTES = 8 * 1024 * 1024


class OutputLineTooLong(Exception):
    """El proceso escribió una línea por encima del tope; ya está muerto."""


@dataclass(frozen=True)
class MemoryStatus:
    """Memoria física del sistema en GB. `None` es «no se sabe», nunca 0: un 0 se lee como un equipo sin memoria."""

    total_gb: float | None
    free_gb: float | None
    commit_pct: float | None


@dataclass(frozen=True)
class AdmissionDecision:
    """Resultado de comprobar si la máquina admite la operación solicitada."""

    allowed: bool
    reason: str
    free_gb: float | None


class _MemoryStatusEx(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


class _IoCounters(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_ulonglong),
        ("WriteOperationCount", ctypes.c_ulonglong),
        ("OtherOperationCount", ctypes.c_ulonglong),
        ("ReadTransferCount", ctypes.c_ulonglong),
        ("WriteTransferCount", ctypes.c_ulonglong),
        ("OtherTransferCount", ctypes.c_ulonglong),
    ]


class _BasicLimitInfo(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_longlong),
        ("PerJobUserTimeLimit", ctypes.c_longlong),
        ("LimitFlags", ctypes.c_ulong),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", ctypes.c_ulong),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", ctypes.c_ulong),
        ("SchedulingClass", ctypes.c_ulong),
    ]


class _ExtendedLimitInfo(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _BasicLimitInfo),
        ("IoInfo", _IoCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
_CREATE_SUSPENDED = 0x00000004


MEMINFO = Path("/proc/meminfo")


def get_memory_status() -> MemoryStatus:
    """La memoria física, en Windows y en Linux. En macOS, o si el sistema no contesta, todo `None`."""
    if os.name == "nt" and hasattr(ctypes, "windll"):
        stat = _MemoryStatusEx()
        stat.dwLength = ctypes.sizeof(_MemoryStatusEx)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            gib = float(1024**3)
            total_gb = round(stat.ullTotalPhys / gib, 2)
            free_gb = round(stat.ullAvailPhys / gib, 2)
            commit_pct = float(stat.dwMemoryLoad)
            return MemoryStatus(total_gb=total_gb, free_gb=free_gb, commit_pct=commit_pct)

    if MEMINFO.is_file():
        values: dict[str, int] = {}
        for line in MEMINFO.read_text(encoding="utf-8", errors="ignore").splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                values[parts[0].rstrip(":")] = int(parts[1])
        total_kb = values.get("MemTotal")
        avail_kb = values.get("MemAvailable", values.get("MemFree"))
        if total_kb and avail_kb is not None:
            gib_kb = float(1024 * 1024)
            pct = round(((total_kb - avail_kb) / total_kb) * 100.0, 1)
            return MemoryStatus(round(total_kb / gib_kb, 2), round(avail_kb / gib_kb, 2), pct)

    return MemoryStatus(None, None, None)


# Valores por defecto del núcleo, medidos en un portátil de 16 GB: con 2 sesiones quedaron 3,95 GB
# libres y con 3, 2,21 GB, sin paginar. En un equipo mayor se quedan cortos, nunca pasados. El código no lee la política
# en cada llamada: una capa que declare `budget.ram_limits` con otros números necesita cambiarlos también aquí.
RAM_MIN_FREE_GB = 1.5
RAM_PARALLEL_MIN_FREE_GB = 1.5
MAX_PARALLEL_SESSIONS = 2


def check_ram_admission(
    free_gb: float | None,
    *,
    min_free_gb: float = RAM_MIN_FREE_GB,
    parallel_min_free_gb: float = RAM_PARALLEL_MIN_FREE_GB,
    parallel: bool = False,
) -> AdmissionDecision:
    """Decide si la memoria disponible permite ejecutar tarea simple o paralela. Sin saber cuánta hay, no frena."""
    if free_gb is None:
        return AdmissionDecision(allowed=True, reason="free RAM unknown on this system: no limit applied", free_gb=None)
    if parallel and free_gb < parallel_min_free_gb:
        return AdmissionDecision(
            allowed=False,
            reason=f"not enough RAM to work in parallel: {free_gb:.2f} GB < {parallel_min_free_gb:.2f} GB",
            free_gb=free_gb,
        )
    if free_gb < min_free_gb:
        return AdmissionDecision(
            allowed=False,
            reason=f"RAM is below the critical floor: {free_gb:.2f} GB < {min_free_gb:.2f} GB",
            free_gb=free_gb,
        )
    return AdmissionDecision(allowed=True, reason="RAM is within the limits", free_gb=free_gb)


def _win_job_dlls():
    """Private WinDLL instances with explicit 64-bit HANDLE (`c_void_p`) signatures."""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll", use_last_error=True)
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    k32.CreateJobObjectW.restype = ctypes.c_void_p
    k32.SetInformationJobObject.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint]
    k32.SetInformationJobObject.restype = ctypes.c_int
    k32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    k32.AssignProcessToJobObject.restype = ctypes.c_int
    k32.TerminateJobObject.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    k32.TerminateJobObject.restype = ctypes.c_int
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    k32.CloseHandle.restype = ctypes.c_int
    ntdll.NtResumeProcess.argtypes = [ctypes.c_void_p]
    ntdll.NtResumeProcess.restype = ctypes.c_long
    return k32, ntdll


def _kill_on_close_job(k32) -> int:
    """Job Object que mata a todos sus procesos al cerrarse su último identificador."""
    job = k32.CreateJobObjectW(None, None)
    if not job:
        raise OSError("could not create a Windows Job Object")

    info = _ExtendedLimitInfo()
    info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not k32.SetInformationJobObject(
        job,
        _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
        ctypes.byref(info),
        ctypes.sizeof(info),
    ):
        k32.CloseHandle(job)
        raise OSError("could not set KILL_ON_JOB_CLOSE on the Job Object")
    return job


def _popen_in_job(k32, ntdll, job: int, cmd: Sequence[str] | str, **kwargs) -> subprocess.Popen:
    """Arranca `cmd` ya dentro de `job`. Nace suspendido: si corriera antes de entrar, un hijo suyo quedaría fuera y nada
    lo mataría. Si no entra, no llega a correr (`OSError`)."""
    proc = subprocess.Popen(cmd, creationflags=_CREATE_SUSPENDED, **kwargs)
    try:
        handle = int(proc._handle)  # type: ignore[attr-defined]
        if not k32.AssignProcessToJobObject(job, handle):
            raise OSError("the process could not enter its Job Object, so it was not started")
        # `Popen` cierra el identificador del hilo, que es lo que pide `ResumeThread`.
        if ntdll.NtResumeProcess(handle) != 0:
            raise OSError("the process of the Job Object could not be resumed")
    except BaseException:
        proc.kill()
        proc.wait()
        for pipe in (proc.stdout, proc.stderr):
            if pipe is not None:
                pipe.close()
        raise
    return proc


def run_in_job_object(
    cmd: Sequence[str] | str,
    *,
    timeout_s: float = 30.0,
    cwd: Path | str | None = None,
    env: Mapping[str, str] | None = None,
    shell: bool = False,
) -> subprocess.CompletedProcess[str]:
    """Ejecuta un comando dentro de un Job Object Windows con KILL_ON_JOB_CLOSE."""
    if os.name != "nt" or not hasattr(ctypes, "windll"):
        return subprocess.run(
            cmd,
            cwd=str(cwd) if cwd else None,
            env=dict(env) if env is not None else None,
            timeout=timeout_s,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=shell,
            check=False,
        )

    k32, ntdll = _win_job_dlls()
    job = _kill_on_close_job(k32)
    job_closed = False
    try:
        proc = _popen_in_job(
            k32,
            ntdll,
            job,
            cmd,
            cwd=str(cwd) if cwd else None,
            env=dict(env) if env is not None else None,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=shell,
        )
        stdout, stderr = proc.communicate(timeout=timeout_s)
        return subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)
    except subprocess.TimeoutExpired as exc:
        k32.CloseHandle(job)
        job_closed = True
        try:
            proc.kill()
        except OSError:
            pass
        out, err = proc.communicate()
        raise subprocess.TimeoutExpired(cmd, timeout_s, output=out, stderr=err) from exc
    finally:
        if not job_closed:
            k32.CloseHandle(job)


def stream_in_job_object(
    cmd: Sequence[str],
    *,
    stdin_file: Path,
    on_line: Callable[[str], None],
    timeout_s: float,
    cwd: Path | str | None = None,
    env: Mapping[str, str] | None = None,
    max_line_bytes: int = MAX_LINE_BYTES,
) -> tuple[int, str]:
    """Corre `cmd` y da a `on_line` cada línea de su salida según llega; devuelve el código y el stderr.

    La entrada es un fichero para que llegue byte a byte (una tubería de texto cambiaría los saltos de línea). Si
    `on_line` lanza, una línea pasa de `max_line_bytes` (`OutputLineTooLong`) o se pasa `timeout_s` (`TimeoutExpired`),
    mata el árbol entero de procesos: en Windows, el Job Object; en el resto, el grupo."""
    windows = os.name == "nt" and hasattr(ctypes, "WinDLL")
    k32, ntdll = _win_job_dlls() if windows else (None, None)
    job = _kill_on_close_job(k32) if windows else None
    expired = threading.Event()
    try:
        with open(stdin_file, "rb") as stdin, tempfile.TemporaryFile() as stderr:
            options = dict(cwd=str(cwd) if cwd else None, env=dict(env) if env is not None else None, stdin=stdin,
                           stdout=subprocess.PIPE, stderr=stderr)
            proc = (_popen_in_job(k32, ntdll, job, list(cmd), **options) if windows
                    else subprocess.Popen(list(cmd), start_new_session=True, **options))

            def _kill() -> None:
                if windows:
                    k32.TerminateJobObject(job, 1)
                else:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass

            def _expire() -> None:
                expired.set()
                _kill()

            timer = threading.Timer(timeout_s, _expire)
            timer.start()
            try:
                assert proc.stdout is not None
                while raw := proc.stdout.readline(max_line_bytes + 1):
                    if len(raw) > max_line_bytes:
                        raise OutputLineTooLong(f"an output line over {max_line_bytes} bytes")
                    on_line(raw.decode("utf-8", "replace"))
                code = proc.wait()
            except BaseException:
                _kill()
                raise
            finally:
                timer.cancel()
                timer.join()  # sin esto podría usar el Job Object ya cerrado
                proc.wait()
                proc.stdout.close()
            if expired.is_set():
                raise subprocess.TimeoutExpired(list(cmd), timeout_s)
            stderr.seek(0)
            return code, stderr.read().decode("utf-8", "replace")
    finally:
        if windows:
            k32.CloseHandle(job)
