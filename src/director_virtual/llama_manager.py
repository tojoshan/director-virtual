r"""Gestor integrado de llama-server para ejecutar y detener modelos locales desde la app.

Lee los perfiles existentes en `E:\llama.cpp\launch\profiles.json` (configurable por
variable de entorno `LLAMA_PROFILES_PATH`) y gestiona el ciclo de vida de
`llama-server.exe` sin Docker ni WSL, permitiendo liberar VRAM limpiamente.
"""

from __future__ import annotations

import atexit
import json
import os
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx

DEFAULT_PROFILES_PATH = Path(os.getenv("LLAMA_PROFILES_PATH", r"E:\llama.cpp\launch\profiles.json"))
DEFAULT_LLAMA_EXE = Path(os.getenv("LLAMA_SERVER_EXE", r"E:\llama.cpp\llama-server.exe"))

_WIN_KILL_JOB_HANDLE: int | None = None
_WIN_JOB_LOCK = threading.Lock()


def attach_kill_on_close(pid: int) -> bool:
    """Asocia un proceso hijo a un Windows Job Object con JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE.

    Garantiza a nivel kernel que si la ventana .bat / servidor Python se cierra (incluso con la X),
    Windows termina inmediatamente llama-server.exe / wgp.py y libera la VRAM.
    """
    global _WIN_KILL_JOB_HANDLE
    if os.name != "nt" or not pid:
        return False
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
        kernel32.SetInformationJobObject.restype = wintypes.BOOL
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        class _BasicLimit(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class _IoCounters(ctypes.Structure):
            _fields_ = [(f"c{i}", ctypes.c_uint64) for i in range(6)]

        class _ExtendedLimit(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", _BasicLimit),
                ("IoInfo", _IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        with _WIN_JOB_LOCK:
            if not _WIN_KILL_JOB_HANDLE:
                job = kernel32.CreateJobObjectW(None, None)
                if not job:
                    return False
                info = _ExtendedLimit()
                info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                ok = kernel32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
                if not ok:
                    kernel32.CloseHandle(job)
                    return False
                _WIN_KILL_JOB_HANDLE = int(job)

        # PROCESS_SET_QUOTA (0x0100) | PROCESS_TERMINATE (0x0001)
        h_proc = kernel32.OpenProcess(0x0101, False, int(pid))
        if not h_proc:
            return False
        try:
            return bool(kernel32.AssignProcessToJobObject(wintypes.HANDLE(_WIN_KILL_JOB_HANDLE), h_proc))
        finally:
            kernel32.CloseHandle(h_proc)
    except Exception:
        return False


@dataclass
class LlamaProfile:
    id: str
    label: str
    model: str
    ctx: int = 16384
    ngl: int = 99
    ncmoe: int | None = None
    mmproj: str | None = None
    extra: list[str] = field(default_factory=list)
    exe: str | None = None
    note: str = ""
    speed: float | None = None

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "label": self.label,
            "model": self.model,
            "ctx": self.ctx,
            "ngl": self.ngl,
            "ncmoe": self.ncmoe,
            "mmproj": self.mmproj,
            "extra": self.extra,
            "exe": self.exe,
            "note": self.note,
            "speed": self.speed,
        }


def load_profiles(profiles_path: Path = DEFAULT_PROFILES_PATH) -> tuple[int, list[LlamaProfile]]:
    """Carga perfiles desde profiles.json. Devuelve (default_port, profiles)."""
    if not profiles_path.exists():
        return 8080, []
    raw = json.loads(profiles_path.read_text(encoding="utf-8"))
    default_port = int(raw.get("default_port", 8080))
    profiles: list[LlamaProfile] = []
    for item in raw.get("models", []):
        profiles.append(
            LlamaProfile(
                id=str(item["id"]),
                label=str(item.get("label", item["id"])),
                model=str(item["model"]),
                ctx=int(item.get("ctx", 16384)),
                ngl=int(item.get("ngl", 99)),
                ncmoe=item.get("ncmoe"),
                mmproj=item.get("mmproj"),
                extra=[str(x) for x in (item.get("extra") or [])],
                exe=item.get("exe"),
                note=str(item.get("note", "")),
                speed=item.get("speed"),
            )
        )
    return default_port, profiles


def build_llama_command(
    profile: LlamaProfile,
    *,
    port: int = 8080,
    host: str = "127.0.0.1",
    ctx_override: int | None = 16384,
    reasoning_off: bool = True,
    default_exe: Path = DEFAULT_LLAMA_EXE,
) -> list[str]:
    """Construye la lista exacta de argumentos para lanzar llama-server.exe."""
    exe = str(profile.exe or default_exe)
    ctx_val = ctx_override if ctx_override is not None else profile.ctx
    cmd = [
        exe,
        "-m",
        profile.model,
        "-ngl",
        str(profile.ngl),
        "-c",
        str(ctx_val),
        "-ctk",
        "q4_0",
        "-ctv",
        "q4_0",
        "-fa",
        "on",
        "-np",
        "1",
        "--host",
        host,
        "--port",
        str(port),
    ]
    if profile.ncmoe:
        cmd.extend(["--n-cpu-moe", str(profile.ncmoe)])
    if profile.mmproj:
        cmd.extend(["--mmproj", profile.mmproj])

    extra = list(profile.extra)
    if "--jinja" not in extra:
        extra.append("--jinja")
    if reasoning_off and "--reasoning" not in extra:
        extra.extend(["--reasoning", "off"])
    cmd.extend(extra)
    return cmd


class LlamaServerManager:
    """Controla una instancia local de llama-server lanzada desde Director Virtual."""

    def __init__(
        self,
        profiles_path: Path = DEFAULT_PROFILES_PATH,
        default_exe: Path = DEFAULT_LLAMA_EXE,
        log_path: Path = Path("out/llama-server.log"),
    ) -> None:
        self.profiles_path = profiles_path
        self.default_exe = default_exe
        self.log_path = log_path
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        self._active_profile: LlamaProfile | None = None
        self._port: int = 8080
        self._host: str = "127.0.0.1"
        self._log_file = None
        self._started_at: float | None = None
        atexit.register(self.stop)

    def list_profiles(self) -> list[LlamaProfile]:
        _, profiles = load_profiles(self.profiles_path)
        return profiles

    def get_profile(self, profile_id: str) -> LlamaProfile:
        for p in self.list_profiles():
            if p.id == profile_id:
                return p
        raise KeyError(f"Perfil de llama.cpp no encontrado: {profile_id}")

    def _probe_health(self, host: str, port: int) -> tuple[bool, str]:
        try:
            with httpx.Client(timeout=1.5) as client:
                r = client.get(f"http://{host}:{port}/health")
                if r.status_code == 200:
                    return True, "ok"
                return False, f"http_{r.status_code}"
        except Exception:
            return False, "unreachable"

    def status(self, port: int | None = None) -> dict:
        with self._lock:
            check_port = port or self._port
            managed_alive = self._proc is not None and self._proc.poll() is None
            exit_code = None if managed_alive or self._proc is None else self._proc.poll()
            healthy, health_detail = self._probe_health(self._host, check_port)

            if managed_alive and healthy:
                state = "running"
            elif managed_alive and not healthy:
                state = "starting"
            elif not managed_alive and healthy:
                state = "external_running"
            elif exit_code is not None and exit_code != 0:
                state = "error"
            else:
                state = "stopped"

            return {
                "state": state,
                "healthy": healthy,
                "health_detail": health_detail,
                "managed": managed_alive,
                "pid": self._proc.pid if managed_alive and self._proc else None,
                "exit_code": exit_code,
                "profile_id": self._active_profile.id if self._active_profile else None,
                "profile_label": self._active_profile.label if self._active_profile else None,
                "url": f"http://{self._host}:{check_port}",
                "uptime_seconds": round(time.time() - self._started_at, 1) if (managed_alive and self._started_at) else None,
                "log_tail": self.read_log_tail(20),
            }

    def read_log_tail(self, lines: int = 20) -> list[str]:
        if not self.log_path.exists():
            return []
        try:
            content = self.log_path.read_text(encoding="utf-8", errors="replace").splitlines()
            return content[-lines:]
        except Exception:
            return []

    def start(
        self,
        profile_id: str,
        *,
        port: int = 8080,
        ctx_override: int | None = 16384,
        reasoning_off: bool = True,
        wait_ready_seconds: float = 0.0,
    ) -> dict:
        profile = self.get_profile(profile_id)
        exe_path = Path(profile.exe or self.default_exe)
        if not exe_path.exists():
            raise FileNotFoundError(f"No se encontro llama-server.exe en: {exe_path}")
        if not Path(profile.model).exists():
            raise FileNotFoundError(f"No se encontro el modelo GGUF en: {profile.model}")

        with self._lock:
            # Detener instancia gestionada previa si existe
            self._stop_locked()

            cmd = build_llama_command(
                profile,
                port=port,
                host=self._host,
                ctx_override=ctx_override,
                reasoning_off=reasoning_off,
                default_exe=self.default_exe,
            )
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            self._log_file = open(self.log_path, "w", encoding="utf-8", errors="replace")

            creationflags = 0
            if os.name == "nt":
                creationflags = subprocess.CREATE_NO_WINDOW

            self._proc = subprocess.Popen(
                cmd,
                cwd=str(exe_path.parent),
                stdout=self._log_file,
                stderr=subprocess.STDOUT,
                creationflags=creationflags,
            )
            attach_kill_on_close(self._proc.pid)
            self._active_profile = profile
            self._port = port
            self._started_at = time.time()

        if wait_ready_seconds > 0:
            deadline = time.time() + wait_ready_seconds
            while time.time() < deadline:
                st = self.status(port=port)
                if st["state"] in ("running", "error", "stopped"):
                    return st
                time.sleep(0.7)

        return self.status(port=port)

    def _stop_locked(self) -> None:
        if self._proc is not None:
            if self._proc.poll() is None:
                self._proc.terminate()
                try:
                    self._proc.wait(timeout=5.0)
                except subprocess.TimeoutExpired:
                    self._proc.kill()
                    self._proc.wait(timeout=3.0)
            self._proc = None
        if self._log_file is not None:
            try:
                self._log_file.close()
            except Exception:
                pass
            self._log_file = None
        self._active_profile = None
        self._started_at = None

    def stop(self) -> dict:
        with self._lock:
            self._stop_locked()
        return self.status()
