r"""Adaptador de integracion local con Wan2GP (Fase 5 — PRD v0.3 seccion 14).

Verificado contra la instalacion local en `X:\Wan2GP`:
- Interprete: `X:\Wan2GP\env_uv\Scripts\python.exe`
- Script: `X:\Wan2GP\wgp.py`
- Interfaz headless oficial (`shared/cli_args.py`):
  `python.exe wgp.py --process <queue.zip> --output-dir <dir> [--dry-run]`
- Gestion de turnos de GPU (seccion 3): detiene `llama-server` antes de lanzar
  Wan2GP para evitar competencia por los 12 GB de VRAM de la RTX 5070.
"""

from __future__ import annotations

import atexit
import json
import os
import subprocess
import threading
import time
import zipfile
from pathlib import Path
from typing import Callable

from director_virtual.llama_manager import LlamaServerManager, attach_kill_on_close

DEFAULT_WAN2GP_DIR = Path(os.getenv("WAN2GP_DIR", r"X:\Wan2GP"))


def resolve_wan2gp_python(wan2gp_dir: Path = DEFAULT_WAN2GP_DIR) -> Path:
    env_override = os.getenv("WAN2GP_PYTHON")
    if env_override:
        return Path(env_override)
    return wan2gp_dir / "env_uv" / "Scripts" / "python.exe"


def package_queue_zip(tasks: list[dict], zip_path: Path) -> Path:
    """Empaqueta una lista de tareas Wan2GP en un `.zip` autocontenido (`queue.json` + imagenes referenciadas)."""
    import copy

    zip_path.parent.mkdir(parents=True, exist_ok=True)
    packaged_tasks = copy.deepcopy(tasks)
    bundled_files: dict[str, Path] = {}

    for task in packaged_tasks:
        tid = task.get("id", 0)
        params = task.get("params")
        if not isinstance(params, dict):
            continue
        for single_key in ("image_start", "image_end"):
            val = params.get(single_key)
            if isinstance(val, str) and val.strip():
                src = Path(val)
                if src.is_file():
                    arcname = f"task{tid}_{single_key}{src.suffix or '.png'}"
                    bundled_files[arcname] = src
                    params[single_key] = arcname
        refs = params.get("image_refs")
        if isinstance(refs, list):
            new_refs: list[str] = []
            for idx, r in enumerate(refs):
                if isinstance(r, str) and r.strip():
                    src = Path(r)
                    if src.is_file():
                        arcname = f"task{tid}_image_refs_{idx}{src.suffix or '.png'}"
                        bundled_files[arcname] = src
                        new_refs.append(arcname)
                    else:
                        new_refs.append(r)
            params["image_refs"] = new_refs

    manifest_text = json.dumps(packaged_tasks, ensure_ascii=False, indent=2)
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("queue.json", manifest_text.encode("utf-8"))
        for arcname, src_path in bundled_files.items():
            zf.write(src_path, arcname=arcname)
    return zip_path


def build_wan2gp_command(
    queue_zip: Path,
    output_dir: Path,
    *,
    wan2gp_dir: Path = DEFAULT_WAN2GP_DIR,
    dry_run: bool = False,
) -> list[str]:
    py_exe = resolve_wan2gp_python(wan2gp_dir)
    wgp_py = wan2gp_dir / "wgp.py"
    cmd = [
        str(py_exe),
        str(wgp_py),
        "--process",
        str(queue_zip.resolve()),
        "--output-dir",
        str(output_dir.resolve()),
    ]
    if dry_run:
        cmd.append("--dry-run")
    return cmd


class Wan2GPAdapter:
    """Ejecuta colas en Wan2GP local gestionando turnos de GPU y logs."""

    def __init__(self, wan2gp_dir: Path = DEFAULT_WAN2GP_DIR) -> None:
        self.wan2gp_dir = Path(wan2gp_dir)
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None
        atexit.register(self.cancel)

    def check_installation(self) -> dict:
        py_exe = resolve_wan2gp_python(self.wan2gp_dir)
        wgp_py = self.wan2gp_dir / "wgp.py"
        return {
            "wan2gp_dir": str(self.wan2gp_dir),
            "python_exe": str(py_exe),
            "python_exists": py_exe.exists(),
            "wgp_py": str(wgp_py),
            "wgp_exists": wgp_py.exists(),
            "ready": py_exe.exists() and wgp_py.exists(),
        }

    def is_running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def cancel(self) -> bool:
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                self._proc.terminate()
                try:
                    self._proc.wait(timeout=5.0)
                except subprocess.TimeoutExpired:
                    self._proc.kill()
                    self._proc.wait(timeout=3.0)
                self._proc = None
                return True
        return False

    def run_queue(
        self,
        *,
        tasks: list[dict],
        queue_zip: Path,
        output_dir: Path,
        log_path: Path,
        dry_run: bool = False,
        release_llm_gpu: bool = True,
        llama_manager: LlamaServerManager | None = None,
        on_progress: Callable[[dict], None] | None = None,
    ) -> dict:
        """Empaqueta la cola, libera VRAM del LLM si corresponde y ejecuta `wgp.py --process`."""
        info = self.check_installation()
        if not info["ready"]:
            raise FileNotFoundError(
                f"Instalacion de Wan2GP incompleta en {self.wan2gp_dir} "
                f"(python={info['python_exists']}, wgp.py={info['wgp_exists']})."
            )

        if release_llm_gpu and llama_manager is not None:
            if on_progress:
                on_progress(
                    {
                        "stage": "gpu_handoff",
                        "message": "Turno de GPU: deteniendo llama-server para liberar VRAM para Wan2GP...",
                        "percent": 8,
                    }
                )
            llama_manager.stop()

        package_queue_zip(tasks, queue_zip)
        output_dir.mkdir(parents=True, exist_ok=True)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        before_mtimes = {
            p.resolve(): p.stat().st_mtime_ns for p in output_dir.rglob("*") if p.is_file()
        }

        cmd = build_wan2gp_command(queue_zip, output_dir, wan2gp_dir=self.wan2gp_dir, dry_run=dry_run)
        label = "validacion (dry-run)" if dry_run else f"generacion ({len(tasks)} tarea/s)"
        if on_progress:
            on_progress({"stage": "wan2gp_start", "message": f"Ejecutando Wan2GP: {label}...", "percent": 20})

        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        t0 = time.perf_counter()

        with open(log_path, "w", encoding="utf-8", errors="replace") as lf:
            with self._lock:
                self._proc = subprocess.Popen(
                    cmd,
                    cwd=str(self.wan2gp_dir),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    creationflags=creationflags,
                )
                attach_kill_on_close(self._proc.pid)
                proc = self._proc

            assert proc.stdout is not None
            tail: list[str] = []
            for raw_line in proc.stdout:
                lf.write(raw_line)
                lf.flush()
                line = raw_line.strip()
                if line:
                    tail.append(line)
                    tail = tail[-25:]
                    if on_progress and any(
                        kw in line.lower() for kw in ("step", "task", "loading", "saving", "saved", "error", "done", "dry")
                    ):
                        on_progress({"stage": "wan2gp_running", "message": f"Wan2GP: {line[:140]}", "percent": 60})

            rc = proc.wait()
            with self._lock:
                self._proc = None

        elapsed = round(time.perf_counter() - t0, 2)
        new_files = sorted(
            str(p.resolve())
            for p in output_dir.rglob("*")
            if p.is_file() and (p.resolve() not in before_mtimes or p.stat().st_mtime_ns > before_mtimes[p.resolve()])
        )

        if rc != 0:
            raise RuntimeError(
                f"Wan2GP termino con codigo {rc} tras {elapsed}s. Revisa el log: {log_path}\n"
                + "\n".join(tail[-5:])
            )

        return {
            "exit_code": rc,
            "elapsed_seconds": elapsed,
            "queue_zip": str(queue_zip),
            "output_dir": str(output_dir),
            "log_path": str(log_path),
            "result_files": new_files,
            "log_tail": tail[-15:],
        }
