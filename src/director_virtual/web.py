"""API HTTP y UI local minima en FastAPI (Fase 1 MVP)."""

from __future__ import annotations

import base64
from contextlib import asynccontextmanager
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse
from pydantic import BaseModel, Field

from director_virtual.exporter import (
    export_project_csv,
    export_project_json,
    export_project_markdown,
)
from director_virtual.llama_manager import DEFAULT_LLAMA_EXE, DEFAULT_PROFILES_PATH, LlamaServerManager
from director_virtual.llm_provider import GeminiProvider, LLMProvider, LlamaCppProvider
from director_virtual.pipeline import (
    JobCancelledError,
    PipelineConfig,
    _compile_prompt_deterministic,
    regenerate_single_shot,
    run_staged_pipeline,
)
from director_virtual.schemas import (
    BibleEntity,
    ContinuityBible,
    DirectionStyle,
    DirectorPreferences,
    ReferenceAsset,
    ShotStatus,
)
from director_virtual.store import ProjectStore
from director_virtual.validator import validate_beat_output
from director_virtual.wan2gp_adapter import DEFAULT_WAN2GP_DIR, Wan2GPAdapter, package_queue_zip
from director_virtual.wan2gp_compiler import (
    MINIMAX_H3_DEFAULT_MODEL_TYPE,
    H3GenerationMode,
    build_flux3_asset_tasks,
    build_flux3_first_frame_tasks,
    build_wan2gp_queue,
    compile_minimax_h3_prompt,
    export_wan2gp_queue_json,
    validate_minimax_h3_prompt,
)

STATIC_INDEX = Path(__file__).parent / "static" / "index.html"


class CreateProjectRequest(BaseModel):
    name: str = Field(..., min_length=1)
    source_text: str = Field(..., min_length=1)
    aspect_ratio: str = "16:9"
    visual_tone: str = ""
    era: str = ""
    prompt_language: str = "en"
    clip_duration_min: float = 4.0
    clip_duration_limit: float = 14.0  # Ventana por clip individual (planos mas largos se extienden con continuidad en Wan2GP)


class UpdateTextRequest(BaseModel):
    source_text: str = Field(..., min_length=1)


class DirectRequest(BaseModel):
    provider: Literal["llamacpp", "gemini"] = "llamacpp"
    url: str = "http://127.0.0.1:8080"
    model: str = "local-model"
    direction_style: DirectionStyle = DirectionStyle.CLASICO
    temperature: float = 0.3
    seed: int | None = 42
    confirm_external: bool = False


class ProposalRequest(BaseModel):
    style: DirectionStyle = DirectionStyle.CONTEMPLATIVO
    label: str = ""
    provider: Literal["llamacpp", "gemini"] = "llamacpp"
    url: str = "http://127.0.0.1:8080"
    model: str = "local-model"
    temperature: float = 0.45
    confirm_external: bool = False


class StatusRequest(BaseModel):
    status: ShotStatus


class EditShotRequest(BaseModel):
    visual_description: str | None = None
    subject_action: str | None = None
    subject_movement: str | None = None
    soundscape: str | None = None
    video_prompt_text: str | None = None
    generation_mode: Literal["new_shot", "continue_last_video"] | None = None
    first_frame_status: Literal["pending", "approved", "rejected"] | None = None
    video_status: Literal["pending", "approved", "rejected"] | None = None


class RegenShotRequest(BaseModel):
    instruction: str = "Propone una alternativa distinta manteniendo la continuidad."
    provider: Literal["llamacpp", "gemini"] = "llamacpp"
    url: str = "http://127.0.0.1:8080"
    model: str = "local-model"
    confirm_external: bool = False


class UpdateBibleRequest(BaseModel):
    entities: list[BibleEntity] = Field(default_factory=list)
    time_and_lighting: str = ""
    blocking: str = ""
    cinematic_continuity: str = ""


class RecompilePromptRequest(BaseModel):
    use_llm: bool = False
    provider: Literal["llamacpp", "gemini"] = "llamacpp"
    url: str = "http://127.0.0.1:8080"
    model: str = "local-model"
    confirm_external: bool = False


class StartLlamaRequest(BaseModel):
    profile_id: str
    port: int = 8080
    ctx_override: int | None = 16384
    reasoning_off: bool = True


class RunWan2GPRequest(BaseModel):
    shot_id: str | None = None
    model_type: str = MINIMAX_H3_DEFAULT_MODEL_TYPE
    mode: H3GenerationMode = "ref2va"
    resolution: str = "832x480"
    include_assets: bool = True
    include_first_frames: bool = False
    continue_subsequent: bool = False
    allow_dialogue: bool = False
    allow_music: bool = False
    dry_run: bool = False
    release_llm_gpu: bool = True
    skip_existing_videos: bool = True
    only_unapproved_videos: bool = False
    new_seed: bool = False


class UploadAssetRequest(BaseModel):
    filename: str = Field(..., min_length=1)
    data_base64: str = Field(..., min_length=4)
    kind: Literal["character", "location", "prop", "style"] = "character"
    scene_id: str | None = None
    entity_id: str | None = None
    shot_id: str | None = None
    slot: Literal["reference", "first_frame", "last_frame"] = "reference"


class GenerateAssetsRequest(BaseModel):
    entity_id: str | None = None
    shot_id: str | None = None
    only_unapproved: bool = False
    seed: int | None = None
    dry_run: bool = False
    release_llm_gpu: bool = True


def _make_provider(provider: str, url: str, model: str, confirm_external: bool) -> LLMProvider:
    if provider == "llamacpp":
        return LlamaCppProvider(base_url=url, model=model)
    if provider == "gemini":
        if not confirm_external:
            raise HTTPException(
                status_code=400,
                detail="Se requiere confirmacion explicita (confirm_external=true) antes de enviar datos a Gemini.",
            )
        resolved = "gemini-3.8-flash" if model in ("", "local-model") else model
        return GeminiProvider(model=resolved)
    raise HTTPException(status_code=400, detail=f"Proveedor no soportado: {provider}")


@dataclass
class JobState:
    job_id: str
    project_id: str
    title: str
    status: str = "running"  # running | completed | error | cancelled
    stage: str = "init"
    message: str = "Iniciando..."
    percent: int = 2
    started_at: float = field(default_factory=time.time)
    finished_at: float | None = None
    error: str | None = None
    log: list[dict] = field(default_factory=list)
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)
    on_cancel: object = field(default=None, repr=False)

    def to_dict(self) -> dict:
        end_t = self.finished_at or time.time()
        return {
            "job_id": self.job_id,
            "project_id": self.project_id,
            "title": self.title,
            "status": self.status,
            "stage": self.stage,
            "message": self.message,
            "percent": self.percent,
            "elapsed_seconds": round(max(0.0, end_t - self.started_at), 1),
            "error": self.error,
            "log": self.log[-15:],
        }


def create_app(
    db_path: Path | str = Path("director_virtual.db"),
    profiles_path: Path = DEFAULT_PROFILES_PATH,
    default_llama_exe: Path = DEFAULT_LLAMA_EXE,
    wan2gp_dir: Path = DEFAULT_WAN2GP_DIR,
) -> FastAPI:
    store = ProjectStore(db_path)
    llama_mgr = LlamaServerManager(profiles_path=profiles_path, default_exe=default_llama_exe)
    wan2gp = Wan2GPAdapter(wan2gp_dir=wan2gp_dir)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        wan2gp.cancel()
        llama_mgr.stop()

    app = FastAPI(title="Director Virtual (Local)", version="0.1.0", lifespan=lifespan)
    jobs_lock = threading.Lock()
    jobs: dict[str, JobState] = {}

    def _start_job(project_id: str, title: str, worker, *, on_cancel=None) -> dict:
        job_id = f"job-{uuid.uuid4().hex[:8]}"
        job = JobState(job_id=job_id, project_id=project_id, title=title, on_cancel=on_cancel)
        with jobs_lock:
            jobs[job_id] = job

        def on_progress(ev: dict) -> None:
            if job.cancel_event.is_set():
                raise JobCancelledError("Tarea detenida por el usuario.")
            with jobs_lock:
                job.stage = ev.get("stage", job.stage)
                job.message = ev.get("message", job.message)
                job.percent = int(ev.get("percent", job.percent))
                job.log.append(
                    {
                        "t": round(time.time() - job.started_at, 1),
                        "stage": job.stage,
                        "message": job.message,
                    }
                )

        def run_wrapper() -> None:
            try:
                worker(on_progress, job.cancel_event)
                with jobs_lock:
                    if job.cancel_event.is_set():
                        job.status = "cancelled"
                        job.stage = "cancelled"
                        job.message = "Tarea detenida por el usuario."
                        job.finished_at = job.finished_at or time.time()
                    else:
                        job.status = "completed"
                        job.percent = 100
                        job.finished_at = time.time()
            except JobCancelledError:
                with jobs_lock:
                    job.status = "cancelled"
                    job.stage = "cancelled"
                    job.message = "Tarea detenida por el usuario."
                    job.finished_at = job.finished_at or time.time()
            except Exception as exc:
                with jobs_lock:
                    if job.cancel_event.is_set():
                        job.status = "cancelled"
                        job.stage = "cancelled"
                        job.message = "Tarea detenida por el usuario."
                    else:
                        job.status = "error"
                        job.error = str(exc)
                        job.message = f"Error: {exc}"
                    job.finished_at = job.finished_at or time.time()

        t = threading.Thread(target=run_wrapper, daemon=True)
        t.start()
        return job.to_dict()

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str) -> dict:
        with jobs_lock:
            job = jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail=f"Job no encontrado: {job_id}")
        return job.to_dict()

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: str) -> dict:
        with jobs_lock:
            job = jobs.get(job_id)
            if job is None:
                raise HTTPException(status_code=404, detail=f"Job no encontrado: {job_id}")
            if job.status != "running":
                return job.to_dict()
            job.cancel_event.set()
            job.status = "cancelled"
            job.stage = "cancelled"
            job.message = "Tarea detenida por el usuario."
            job.finished_at = time.time()
            job.log.append(
                {
                    "t": round(job.finished_at - job.started_at, 1),
                    "stage": "cancelled",
                    "message": "Cancelacion solicitada por el usuario.",
                }
            )
            cancel_cb = job.on_cancel
        if callable(cancel_cb):
            try:
                cancel_cb()
            except Exception:
                pass
        return job.to_dict()

    @app.get("/api/projects/{project_id}/active-job")
    def get_active_job(project_id: str) -> dict:
        with jobs_lock:
            running = [j for j in jobs.values() if j.project_id == project_id and j.status == "running"]
        if not running:
            return {"active": False, "job": None}
        latest = max(running, key=lambda j: j.started_at)
        return {"active": True, "job": latest.to_dict()}

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return STATIC_INDEX.read_text(encoding="utf-8")

    # ------------------------------------------------------------------
    # Gestion integrada de llama-server local
    # ------------------------------------------------------------------

    @app.get("/api/llama/profiles")
    def llama_profiles() -> dict:
        return {
            "profiles_path": str(llama_mgr.profiles_path),
            "profiles": [p.to_dict() for p in llama_mgr.list_profiles()],
        }

    @app.get("/api/llama/status")
    def llama_status(port: int = 8080) -> dict:
        return llama_mgr.status(port=port)

    @app.post("/api/llama/start")
    def llama_start(req: StartLlamaRequest) -> dict:
        try:
            return llama_mgr.start(
                req.profile_id,
                port=req.port,
                ctx_override=req.ctx_override,
                reasoning_off=req.reasoning_off,
                wait_ready_seconds=0.0,
            )
        except (KeyError, FileNotFoundError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.post("/api/llama/stop")
    def llama_stop() -> dict:
        return llama_mgr.stop()

    @app.get("/api/projects")
    def list_projects() -> list[dict]:
        return [p.__dict__ for p in store.list_projects()]

    @app.post("/api/projects")
    def create_project(req: CreateProjectRequest) -> dict:
        proj = store.create_project(**req.model_dump())
        return proj.__dict__

    @app.get("/api/projects/{project_id}")
    def get_project(project_id: str) -> dict:
        try:
            proj = store.get_project(project_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        bibles = store.get_latest_bibles(project_id)
        beats = store.get_beats_with_shots(project_id)
        bible_by_scene = {b.scene_id: b for b in bibles}
        validations = {}
        for beat in beats:
            bib = bible_by_scene.get(beat.scene_id)
            if bib:
                rep = validate_beat_output(
                    beat,
                    bib,
                    clip_duration_min=proj.clip_duration_min,
                    clip_duration_limit=proj.clip_duration_limit,
                    target_total_duration=proj.target_duration_seconds,
                )
                validations[beat.beat_id] = {
                    "is_valid": rep.is_valid,
                    "errors": [e.__dict__ for e in rep.errors],
                    "warnings": [w.__dict__ for w in rep.warnings],
                }
        proposals = [
            {
                "proposal_id": pr.proposal_id,
                "style": pr.style,
                "label": pr.label,
                "is_active": pr.is_active,
                "created_at": pr.created_at,
                "bibles": [b.model_dump() for b in pr.bibles],
                "beats": [b.model_dump() for b in pr.beats],
            }
            for pr in store.list_proposals(project_id)
        ]
        prefs = proj.preferences()
        minimax_h3_prompts: dict[str, str] = {}
        minimax_h3_checks: dict[str, dict] = {}
        for beat in beats:
            bib = bible_by_scene.get(beat.scene_id)
            for sh in beat.shots:
                sh_mode: H3GenerationMode = (
                    "continue_last_video" if sh.generation_mode == "continue_last_video" else "ref2va"
                )
                h3_txt = compile_minimax_h3_prompt(
                    sh,
                    bib,
                    mode=sh_mode,
                    has_first_frame=bool(sh.first_frame),
                    allow_dialogue=prefs.allow_dialogue,
                    allow_music=prefs.allow_music,
                )
                minimax_h3_prompts[sh.shot_id] = h3_txt
                minimax_h3_checks[sh.shot_id] = validate_minimax_h3_prompt(
                    h3_txt,
                    allow_dialogue=prefs.allow_dialogue,
                    allow_music=prefs.allow_music,
                )

        wan2gp_jobs = store.list_wan2gp_jobs(project_id)
        shot_videos: dict[str, str] = {}
        video_exts = {".mp4", ".webm", ".mov"}
        candidate_videos: list[Path] = []
        videos_dir = Path("out") / project_id / "videos"
        if videos_dir.is_dir():
            candidate_videos.extend(
                [f for f in videos_dir.iterdir() if f.is_file() and f.suffix.lower() in video_exts]
            )
        legacy_root = Path("out") / "wan2gp_jobs"
        if legacy_root.is_dir():
            for vf in legacy_root.glob(f"*/outputs/{project_id}_*"):
                if vf.is_file() and vf.suffix.lower() in video_exts:
                    candidate_videos.append(vf)
        for j in wan2gp_jobs:
            for rf in j.get("result_files") or []:
                rp = Path(rf)
                if rp.is_file() and rp.suffix.lower() in video_exts:
                    candidate_videos.append(rp)
        # Deduplicar por ruta resuelta y ordenar del mas reciente al mas antiguo
        unique_videos = list({v.resolve(): v.resolve() for v in candidate_videos}.values())
        unique_videos.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        for beat in beats:
            for sh in beat.shots:
                needle = f"_{sh.shot_id}"
                matched_vid = next((v for v in unique_videos if needle in v.name), None)
                if matched_vid is not None:
                    shot_videos[sh.shot_id] = str(matched_vid)

        return {
            "project": proj.__dict__,
            "preferences": prefs.model_dump(),
            "bibles": [b.model_dump() for b in bibles],
            "beats": [b.model_dump() for b in beats],
            "validations": validations,
            "proposals": proposals,
            "wan2gp_jobs": wan2gp_jobs,
            "shot_videos": shot_videos,
            "minimax_h3_prompts": minimax_h3_prompts,
            "minimax_h3_checks": minimax_h3_checks,
        }

    @app.put("/api/projects/{project_id}/preferences")
    def update_preferences(project_id: str, prefs: DirectorPreferences) -> dict:
        try:
            saved = store.save_preferences(project_id, prefs)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return saved.model_dump()

    @app.put("/api/projects/{project_id}/bibles/{scene_id}")
    def update_bible(project_id: str, scene_id: str, req: UpdateBibleRequest) -> dict:
        """Edita la biblia de continuidad, incrementa version y marca `stale` tomas afectadas (Fase 3)."""
        try:
            store.get_project(project_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        existing = {b.scene_id: b for b in store.get_latest_bibles(project_id)}.get(scene_id)
        bible_id = existing.id if existing else f"bible-{scene_id}"
        next_bible = ContinuityBible(
            id=bible_id,
            scene_id=scene_id,
            version=(existing.version + 1) if existing else 1,
            entities=req.entities,
            time_and_lighting=req.time_and_lighting,
            blocking=req.blocking,
            cinematic_continuity=req.cinematic_continuity,
            visual_references=existing.visual_references if existing else [],
        )
        saved_bible, marked_stale, locked_conflicts = store.update_bible_and_mark_stale(project_id, next_bible)
        return {
            "bible": saved_bible.model_dump(),
            "marked_stale": marked_stale,
            "locked_conflicts": locked_conflicts,
        }

    @app.post("/api/projects/{project_id}/shots/{shot_id}/recompile-prompt")
    def recompile_shot_prompt(project_id: str, shot_id: str, req: RecompilePromptRequest) -> dict:
        """Recompila el video_prompt de una toma con la biblia vigente sin regenerar la toma completa."""
        try:
            proj = store.get_project(project_id)
            sh = store.get_shot(project_id, shot_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if sh.status == ShotStatus.LOCKED:
            raise HTTPException(status_code=409, detail="La toma esta bloqueada (locked).")

        bible = {b.scene_id: b for b in store.get_latest_bibles(project_id)}.get(sh.scene_id)
        if bible is None:
            raise HTTPException(status_code=404, detail=f"No existe biblia para la escena {sh.scene_id}")

        updated = sh.model_copy(deep=True)
        updated.bible_entity_ids = [eid for eid in updated.bible_entity_ids if eid in bible.entity_ids()]
        updated.bible_version_compiled = bible.version
        updated.status = ShotStatus.PROPOSED
        prefs = proj.preferences()
        target_lang = "en" if proj.prompt_language.lower().startswith("en") else proj.prompt_language

        if req.use_llm:
            provider = _make_provider(req.provider, req.url, req.model, req.confirm_external)
            from director_virtual.pipeline import SYSTEM_STAGE6
            from director_virtual.schemas import Stage6CompiledPromptResult, VideoPrompt

            emap = bible.entity_map()
            canon_lines = [
                f"- {eid}: {emap[eid].canonical_description}"
                for eid in updated.bible_entity_ids
                if eid in emap
            ]
            canon_block = "\n".join(canon_lines) if canon_lines else "(none)"
            compiled, _ = provider.generate_structured(
                stage=f"recompile_prompt:{updated.shot_id}",
                system_prompt=SYSTEM_STAGE6,
                user_prompt=(
                    f"Target language: English ({target_lang}). You MUST write `text` 100% in English.\n"
                    f"Canonical bible descriptions (translate/weave naturally, NEVER output internal IDs like CHAR-1/LOC-1):\n{canon_block}\n\n"
                    f"Shot details:\n"
                    f"- Shot size / angle: {updated.shot_size.value}, {updated.camera_angle.value}\n"
                    f"- Camera: {updated.camera_movement.type.value} ({updated.camera_movement.motivation})\n"
                    f"- Visual: {updated.visual_description}\n"
                    f"- Subject action: {updated.subject_action}\n"
                    f"- Subject movement: {updated.subject_movement}\n"
                    f"- Lighting: {updated.lighting_and_color or bible.time_and_lighting or 'natural'}\n\n"
                    "Write one concise English paragraph (60 to 110 words) ready for MiniMax H3."
                ),
                response_model=Stage6CompiledPromptResult,
                max_tokens=512,
            )
            updated.video_prompt = VideoPrompt(
                text=compiled.text,
                language=target_lang,
                target_model="minimax_h3",
            )
        else:
            # Determinista sin pisar el ingles con descripcion en espanol:
            # compila directamente al formato oficial MiniMax H3 en ingles con la biblia vigente.
            from director_virtual.schemas import VideoPrompt

            sh_mode: H3GenerationMode = (
                "continue_last_video" if updated.generation_mode == "continue_last_video" else "ref2va"
            )
            h3_text = compile_minimax_h3_prompt(
                updated,
                bible,
                mode=sh_mode,
                has_first_frame=bool(updated.first_frame),
                allow_dialogue=prefs.allow_dialogue,
                allow_music=prefs.allow_music,
            )
            updated.video_prompt = VideoPrompt(
                text=h3_text,
                language=target_lang,
                target_model="minimax_h3",
            )

        saved = store.save_new_shot_version(project_id, updated)
        return saved.model_dump()

    @app.post("/api/projects/{project_id}/recompile-all-prompts")
    def recompile_all_prompts_job(project_id: str, req: RecompilePromptRequest) -> dict:
        """Recompila en segundo plano todos los prompts H3 (en ingles) de las tomas no bloqueadas."""
        try:
            proj = store.get_project(project_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        bibles = {b.scene_id: b for b in store.get_latest_bibles(project_id)}
        beats = store.get_beats_with_shots(project_id)
        target_shots = [
            sh
            for b in beats
            for sh in b.shots
            if sh.status not in (ShotStatus.LOCKED, ShotStatus.REJECTED) and sh.scene_id in bibles
        ]
        if not target_shots:
            raise HTTPException(status_code=400, detail="No hay tomas editables para regenerar prompts.")

        provider = _make_provider(req.provider, req.url, req.model, req.confirm_external) if req.use_llm else None
        prefs = proj.preferences()
        target_lang = "en" if proj.prompt_language.lower().startswith("en") else proj.prompt_language

        def worker(on_progress, cancel_event):
            from director_virtual.pipeline import SYSTEM_STAGE6
            from director_virtual.schemas import Stage6CompiledPromptResult, VideoPrompt

            total = len(target_shots)
            updated_count = 0
            for idx, sh in enumerate(target_shots, start=1):
                if cancel_event.is_set():
                    raise JobCancelledError("Tarea detenida por el usuario.")
                pct = int(5 + (idx - 1) / max(total, 1) * 90)
                on_progress(
                    {
                        "stage": "recompile_all",
                        "message": f"Regenerando prompt H3 {idx}/{total} ({sh.shot_id})...",
                        "percent": pct,
                    }
                )
                bible = bibles[sh.scene_id]
                updated = sh.model_copy(deep=True)
                updated.bible_entity_ids = [eid for eid in updated.bible_entity_ids if eid in bible.entity_ids()]
                updated.bible_version_compiled = bible.version
                if updated.status == ShotStatus.STALE:
                    updated.status = ShotStatus.PROPOSED

                if req.use_llm and provider is not None:
                    emap = bible.entity_map()
                    canon_lines = [
                        f"- {eid}: {emap[eid].canonical_description}"
                        for eid in updated.bible_entity_ids
                        if eid in emap
                    ]
                    canon_block = "\n".join(canon_lines) if canon_lines else "(none)"
                    compiled, _ = provider.generate_structured(
                        stage=f"recompile_all:{updated.shot_id}",
                        system_prompt=SYSTEM_STAGE6,
                        user_prompt=(
                            f"Target language: English ({target_lang}). You MUST write `text` 100% in English.\n"
                            f"Canonical bible descriptions (translate/weave naturally, NEVER output internal IDs):\n{canon_block}\n\n"
                            f"Shot details:\n"
                            f"- Shot size / angle: {updated.shot_size.value}, {updated.camera_angle.value}\n"
                            f"- Camera: {updated.camera_movement.type.value} ({updated.camera_movement.motivation})\n"
                            f"- Visual: {updated.visual_description}\n"
                            f"- Spatial composition & orientation: {updated.composition or 'grounded natural alignment'}\n"
                            f"- Subject action: {updated.subject_action}\n"
                            f"- Subject movement: {updated.subject_movement}\n"
                            f"- Lighting: {updated.lighting_and_color or bible.time_and_lighting or 'natural'}\n\n"
                            "Write one concise English paragraph (60 to 110 words) ready for MiniMax H3 and Flux 3 Klein."
                        ),
                        response_model=Stage6CompiledPromptResult,
                        max_tokens=512,
                    )
                    if cancel_event.is_set():
                        raise JobCancelledError("Tarea detenida por el usuario.")
                    updated.video_prompt = VideoPrompt(
                        text=compiled.text,
                        language=target_lang,
                        target_model="minimax_h3",
                    )
                else:
                    sh_mode: H3GenerationMode = (
                        "continue_last_video" if updated.generation_mode == "continue_last_video" else "ref2va"
                    )
                    h3_text = compile_minimax_h3_prompt(
                        updated,
                        bible,
                        mode=sh_mode,
                        has_first_frame=bool(updated.first_frame),
                        allow_dialogue=prefs.allow_dialogue,
                        allow_music=prefs.allow_music,
                    )
                    updated.video_prompt = VideoPrompt(
                        text=h3_text,
                        language=target_lang,
                        target_model="minimax_h3",
                    )
                store.save_new_shot_version(project_id, updated)
                updated_count += 1

            on_progress(
                {
                    "stage": "done",
                    "message": f"{updated_count} prompt(s) H3 regenerados en ingles.",
                    "percent": 100,
                }
            )

        mode_lbl = f"LLM ({req.provider})" if req.use_llm else "determinista"
        return _start_job(project_id, f"Regenerando {len(target_shots)} prompts H3 ({mode_lbl})", worker)

    @app.put("/api/projects/{project_id}/text")
    def update_text(project_id: str, req: UpdateTextRequest) -> dict:
        try:
            stale_ids = store.update_source_text(project_id, req.source_text)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"project_id": project_id, "marked_stale": stale_ids}

    @app.post("/api/projects/{project_id}/direct")
    def direct_project(project_id: str, req: DirectRequest) -> dict:
        try:
            proj = store.get_project(project_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        provider = _make_provider(req.provider, req.url, req.model, req.confirm_external)
        cfg = PipelineConfig(
            project_id=proj.project_id,
            clip_duration_min=proj.clip_duration_min,
            clip_duration_limit=proj.clip_duration_limit,
            target_total_duration=proj.target_duration_seconds,
            prompt_language=proj.prompt_language,
            direction_style=req.direction_style.value,
            preferences=proj.preferences(),
            temperature=req.temperature,
            seed=req.seed,
        )
        try:
            res = run_staged_pipeline(proj.source_text, provider, config=cfg)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        for bible in res.bibles:
            store.save_bible(project_id, bible)
        for beat in res.beats:
            store.save_beat_result(project_id, beat)
        store.save_proposal(
            project_id,
            style=req.direction_style.value,
            label=f"Principal ({req.direction_style.value})",
            bibles=res.bibles,
            beats=res.beats,
            is_active=True,
        )

        return get_project(project_id)

    @app.post("/api/projects/{project_id}/direct-job")
    def direct_project_job(project_id: str, req: DirectRequest) -> dict:
        """Lanza la direccion en segundo plano devolviendo job_id para progreso en vivo."""
        try:
            proj = store.get_project(project_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        provider = _make_provider(req.provider, req.url, req.model, req.confirm_external)
        cfg = PipelineConfig(
            project_id=proj.project_id,
            clip_duration_min=proj.clip_duration_min,
            clip_duration_limit=proj.clip_duration_limit,
            target_total_duration=proj.target_duration_seconds,
            prompt_language=proj.prompt_language,
            direction_style=req.direction_style.value,
            preferences=proj.preferences(),
            temperature=req.temperature,
            seed=req.seed,
        )

        def worker(on_progress, cancel_event):
            res = run_staged_pipeline(
                proj.source_text,
                provider,
                config=cfg,
                on_progress=on_progress,
                cancel_event=cancel_event,
            )
            if cancel_event.is_set():
                raise JobCancelledError("Tarea detenida por el usuario.")
            on_progress({"stage": "saving", "message": "Guardando biblia y tomas en SQLite...", "percent": 98})
            for bible in res.bibles:
                store.save_bible(project_id, bible)
            for beat in res.beats:
                store.save_beat_result(project_id, beat)
            store.save_proposal(
                project_id,
                style=req.direction_style.value,
                label=f"Principal ({req.direction_style.value})",
                bibles=res.bibles,
                beats=res.beats,
                is_active=True,
            )
            on_progress(
                {
                    "stage": "done",
                    "message": f"Listo — {sum(len(b.shots) for b in res.beats)} tomas guardadas.",
                    "percent": 100,
                }
            )

        return _start_job(project_id, f"Dirigiendo escena ({req.provider} · {req.direction_style.value})", worker)

    @app.post("/api/projects/{project_id}/proposals-job")
    def create_proposal_job(project_id: str, req: ProposalRequest) -> dict:
        """Lanza una propuesta global alternativa en segundo plano con progreso en vivo."""
        try:
            proj = store.get_project(project_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        provider = _make_provider(req.provider, req.url, req.model, req.confirm_external)
        cfg = PipelineConfig(
            project_id=proj.project_id,
            clip_duration_min=proj.clip_duration_min,
            clip_duration_limit=proj.clip_duration_limit,
            target_total_duration=proj.target_duration_seconds,
            prompt_language=proj.prompt_language,
            direction_style=req.style.value,
            preferences=proj.preferences(),
            temperature=req.temperature,
            seed=None,
        )

        def worker(on_progress, cancel_event):
            res = run_staged_pipeline(
                proj.source_text,
                provider,
                config=cfg,
                on_progress=on_progress,
                cancel_event=cancel_event,
            )
            if cancel_event.is_set():
                raise JobCancelledError("Tarea detenida por el usuario.")
            label = req.label.strip() or f"Alternativa ({req.style.value})"
            store.save_proposal(
                project_id,
                style=req.style.value,
                label=label,
                bibles=res.bibles,
                beats=res.beats,
                is_active=False,
            )
            on_progress({"stage": "done", "message": f"Propuesta '{label}' lista para comparar.", "percent": 100})

        return _start_job(project_id, f"Generando alternativa ({req.style.value})", worker)

    @app.post("/api/projects/{project_id}/shots/{shot_id}/regen-job")
    def regen_shot_job(project_id: str, shot_id: str, req: RegenShotRequest) -> dict:
        """Regenera UNA toma en segundo plano con progreso en vivo."""
        try:
            proj = store.get_project(project_id)
            sh = store.get_shot(project_id, shot_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if sh.status == ShotStatus.LOCKED:
            raise HTTPException(status_code=409, detail="La toma esta bloqueada (locked).")
        beats = {b.beat_id: b for b in store.get_beats_with_shots(project_id)}
        bibles = {b.scene_id: b for b in store.get_latest_bibles(project_id)}
        provider = _make_provider(req.provider, req.url, req.model, req.confirm_external)
        cfg = PipelineConfig(
            project_id=proj.project_id,
            clip_duration_min=proj.clip_duration_min,
            clip_duration_limit=proj.clip_duration_limit,
            prompt_language=proj.prompt_language,
        )

        def worker(on_progress, cancel_event):
            new_shot, _ = regenerate_single_shot(
                shot=sh,
                beat_text=beats[sh.beat_id].source_text,
                dramatic_intent=beats[sh.beat_id].dramatic_intent,
                bible=bibles[sh.scene_id],
                provider=provider,
                instruction=req.instruction,
                config=cfg,
                on_progress=on_progress,
                cancel_event=cancel_event,
            )
            if cancel_event.is_set():
                raise JobCancelledError("Tarea detenida por el usuario.")
            saved = store.save_new_shot_version(project_id, new_shot)
            on_progress({"stage": "done", "message": f"Nueva version v{saved.version} lista para {shot_id}.", "percent": 100})

        return _start_job(project_id, f"Regenerando {shot_id}", worker)

    @app.post("/api/projects/{project_id}/proposals")
    def create_proposal(project_id: str, req: ProposalRequest) -> dict:
        """Genera una propuesta global alternativa sin sobrescribir la continuidad principal."""
        try:
            proj = store.get_project(project_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        provider = _make_provider(req.provider, req.url, req.model, req.confirm_external)
        cfg = PipelineConfig(
            project_id=proj.project_id,
            clip_duration_min=proj.clip_duration_min,
            clip_duration_limit=proj.clip_duration_limit,
            target_total_duration=proj.target_duration_seconds,
            prompt_language=proj.prompt_language,
            direction_style=req.style.value,
            preferences=proj.preferences(),
            temperature=req.temperature,
            seed=None,
        )
        try:
            res = run_staged_pipeline(proj.source_text, provider, config=cfg)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        label = req.label.strip() or f"Alternativa ({req.style.value})"
        prop = store.save_proposal(
            project_id,
            style=req.style.value,
            label=label,
            bibles=res.bibles,
            beats=res.beats,
            is_active=False,
        )
        return {
            "proposal_id": prop.proposal_id,
            "style": prop.style,
            "label": prop.label,
            "is_active": prop.is_active,
            "created_at": prop.created_at,
        }

    @app.post("/api/projects/{project_id}/proposals/{proposal_id}/activate")
    def activate_proposal(project_id: str, proposal_id: str) -> dict:
        try:
            store.activate_proposal(project_id, proposal_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return get_project(project_id)

    @app.get("/api/projects/{project_id}/shots/{shot_id}/history")
    def shot_history(project_id: str, shot_id: str) -> list[dict]:
        hist = store.get_shot_history(project_id, shot_id)
        if not hist:
            raise HTTPException(status_code=404, detail=f"Sin historial para {shot_id}")
        return [s.model_dump() for s in hist]

    @app.post("/api/projects/{project_id}/shots/{shot_id}/restore/{version}")
    def restore_shot(project_id: str, shot_id: str, version: int) -> dict:
        try:
            saved = store.restore_shot_version(project_id, shot_id, version)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return saved.model_dump()

    @app.patch("/api/projects/{project_id}/shots/{shot_id}/status")
    def set_status(project_id: str, shot_id: str, req: StatusRequest) -> dict:
        try:
            sh = store.set_shot_status(project_id, shot_id, req.status)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return sh.model_dump()

    @app.patch("/api/projects/{project_id}/shots/{shot_id}")
    def edit_shot(project_id: str, shot_id: str, req: EditShotRequest) -> dict:
        try:
            sh = store.get_shot(project_id, shot_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        if req.visual_description is not None:
            sh.visual_description = req.visual_description
        if req.subject_action is not None:
            sh.subject_action = req.subject_action
        if req.subject_movement is not None:
            sh.subject_movement = req.subject_movement
        if req.soundscape is not None:
            sh.soundscape = req.soundscape
        if req.video_prompt_text is not None:
            sh.video_prompt.text = req.video_prompt_text
        if req.generation_mode is not None:
            sh.generation_mode = req.generation_mode
        if req.first_frame_status is not None:
            sh.first_frame_status = req.first_frame_status
        if req.video_status is not None:
            sh.video_status = req.video_status

        try:
            saved = store.save_new_shot_version(project_id, sh)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return saved.model_dump()

    @app.post("/api/projects/{project_id}/shots/{shot_id}/regen")
    def regen_shot(project_id: str, shot_id: str, req: RegenShotRequest) -> dict:
        try:
            proj = store.get_project(project_id)
            sh = store.get_shot(project_id, shot_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        if sh.status == ShotStatus.LOCKED:
            raise HTTPException(status_code=409, detail="La toma esta bloqueada (locked).")

        beats = {b.beat_id: b for b in store.get_beats_with_shots(project_id)}
        bibles = {b.scene_id: b for b in store.get_latest_bibles(project_id)}
        provider = _make_provider(req.provider, req.url, req.model, req.confirm_external)
        cfg = PipelineConfig(
            project_id=proj.project_id,
            clip_duration_min=proj.clip_duration_min,
            clip_duration_limit=proj.clip_duration_limit,
            prompt_language=proj.prompt_language,
        )
        try:
            new_shot, _ = regenerate_single_shot(
                shot=sh,
                beat_text=beats[sh.beat_id].source_text,
                dramatic_intent=beats[sh.beat_id].dramatic_intent,
                bible=bibles[sh.scene_id],
                provider=provider,
                instruction=req.instruction,
                config=cfg,
            )
            saved = store.save_new_shot_version(project_id, new_shot)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return saved.model_dump()

    @app.get("/api/projects/{project_id}/export/{fmt}")
    def export_project(project_id: str, fmt: Literal["json", "md", "csv"]) -> PlainTextResponse:
        try:
            proj = store.get_project(project_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        bibles = store.get_latest_bibles(project_id)
        beats = store.get_beats_with_shots(project_id)
        if fmt == "json":
            return PlainTextResponse(export_project_json(proj, bibles, beats), media_type="application/json")
        if fmt == "md":
            return PlainTextResponse(export_project_markdown(proj, bibles, beats), media_type="text/markdown")
        return PlainTextResponse(export_project_csv(beats), media_type="text/csv")

    @app.get("/api/projects/{project_id}/export-wan2gp")
    def export_wan2gp_queue(
        project_id: str,
        model_type: str = MINIMAX_H3_DEFAULT_MODEL_TYPE,
        mode: H3GenerationMode = "ref2va",
        resolution: str = "832x480",
        include_assets: bool = True,
        include_first_frames: bool = False,
        continue_subsequent: bool = False,
        allow_dialogue: bool = False,
        allow_music: bool = False,
    ) -> PlainTextResponse:
        """Exporta cola JSON nativa para Wan2GP (480p H3 + Flux Klein)."""
        try:
            proj = store.get_project(project_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        bibles = store.get_latest_bibles(project_id)
        beats = store.get_beats_with_shots(project_id)
        content = export_wan2gp_queue_json(
            proj,
            bibles,
            beats,
            model_type=model_type,
            mode=mode,
            resolution=resolution,
            include_asset_jobs=include_assets,
            include_first_frame_jobs=include_first_frames,
            continue_subsequent_shots=continue_subsequent,
            allow_dialogue=allow_dialogue,
            allow_music=allow_music,
        )
        headers = {"Content-Disposition": f'attachment; filename="{project_id}_wan2gp_queue.json"'}
        return PlainTextResponse(content, media_type="application/json", headers=headers)

    @app.get("/api/projects/{project_id}/export-wan2gp-zip")
    def export_wan2gp_queue_zip(
        project_id: str,
        model_type: str = MINIMAX_H3_DEFAULT_MODEL_TYPE,
        mode: H3GenerationMode = "ref2va",
        resolution: str = "832x480",
        include_assets: bool = True,
        include_first_frames: bool = False,
        continue_subsequent: bool = False,
        allow_dialogue: bool = False,
        allow_music: bool = False,
    ) -> FileResponse:
        """Exporta un `queue.zip` autocontenido (queue.json + imagenes) listo para cargar en Wan2GP."""
        try:
            proj = store.get_project(project_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        bibles = store.get_latest_bibles(project_id)
        beats = store.get_beats_with_shots(project_id)
        tasks = build_wan2gp_queue(
            proj,
            bibles,
            beats,
            model_type=model_type,
            mode=mode,
            resolution=resolution,
            include_asset_jobs=include_assets,
            include_first_frame_jobs=include_first_frames,
            continue_subsequent_shots=continue_subsequent,
            allow_dialogue=allow_dialogue,
            allow_music=allow_music,
        )
        zip_path = Path("out") / project_id / "jobs" / f"{project_id}_wan2gp_queue.zip"
        package_queue_zip(tasks, zip_path)
        return FileResponse(
            zip_path,
            media_type="application/zip",
            filename=f"{project_id}_wan2gp_queue.zip",
        )

    # ------------------------------------------------------------------
    # Integracion directa Wan2GP (Fase 5 — turnos de GPU + vinculo DB)
    # ------------------------------------------------------------------

    @app.get("/api/wan2gp/status")
    def wan2gp_status() -> dict:
        info = wan2gp.check_installation()
        info["running"] = wan2gp.is_running()
        return info

    @app.post("/api/wan2gp/cancel")
    def wan2gp_cancel() -> dict:
        cancelled = wan2gp.cancel()
        return {"cancelled": cancelled}

    @app.get("/api/projects/{project_id}/wan2gp/jobs")
    def wan2gp_list_jobs(project_id: str) -> list[dict]:
        return store.list_wan2gp_jobs(project_id)

    @app.post("/api/projects/{project_id}/wan2gp/run")
    def wan2gp_run(project_id: str, req: RunWan2GPRequest) -> dict:
        try:
            proj = store.get_project(project_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        if wan2gp.is_running():
            raise HTTPException(status_code=409, detail="Ya hay una ejecucion de Wan2GP en curso.")

        bibles = store.get_latest_bibles(project_id)
        beats = store.get_beats_with_shots(project_id)

        target_shot_id = req.shot_id or "ALL"
        target_shot_version: int | None = None
        if req.shot_id:
            filtered_beats = []
            for b in beats:
                matched = [s for s in b.shots if s.shot_id == req.shot_id]
                if matched:
                    target_shot_version = matched[0].version
                    cloned_b = b.model_copy(deep=True)
                    cloned_b.shots = matched
                    filtered_beats.append(cloned_b)
            if not filtered_beats:
                raise HTTPException(status_code=404, detail=f"Toma no encontrada: {req.shot_id}")
            beats = filtered_beats

        skip_shot_ids: set[str] = set()
        if req.only_unapproved_videos and not req.shot_id:
            for b in beats:
                for sh in b.shots:
                    if sh.video_status == "approved":
                        skip_shot_ids.add(sh.shot_id)
        elif req.skip_existing_videos and not req.shot_id:
            vdir = Path("out") / project_id / "videos"
            existing_names = [f.name for f in vdir.iterdir() if f.is_file() and f.suffix.lower() in {".mp4", ".webm", ".mov"}] if vdir.is_dir() else []
            for b in beats:
                for sh in b.shots:
                    if any(f"_{sh.shot_id}" in nm for nm in existing_names):
                        skip_shot_ids.add(sh.shot_id)

        tasks = build_wan2gp_queue(
            proj,
            bibles,
            beats,
            model_type=req.model_type,
            mode=req.mode,
            resolution=req.resolution,
            include_asset_jobs=req.include_assets and not bool(req.shot_id),
            include_first_frame_jobs=req.include_first_frames,
            continue_subsequent_shots=req.continue_subsequent and not bool(req.shot_id),
            allow_dialogue=req.allow_dialogue,
            allow_music=req.allow_music,
            skip_shot_ids=skip_shot_ids or None,
            force_new_seed=bool(req.new_seed or req.only_unapproved_videos),
        )
        if not tasks:
            raise HTTPException(status_code=400, detail="No hay tomas activas para enviar a Wan2GP.")

        run_id = f"wgp-{uuid.uuid4().hex[:8]}"
        proj_out = Path("out") / project_id
        queue_zip = proj_out / "jobs" / f"{run_id}_queue.zip"
        out_dir = proj_out / "videos"
        log_path = proj_out / "jobs" / f"{run_id}.log"

        store.create_wan2gp_job(
            job_id=run_id,
            project_id=project_id,
            shot_id=target_shot_id,
            shot_version=target_shot_version,
            mode=req.mode,
            resolution=req.resolution,
            dry_run=req.dry_run,
            queue_zip_path=str(queue_zip),
            output_dir=str(out_dir),
            log_path=str(log_path),
        )

        title = f"Wan2GP {'Dry-Run' if req.dry_run else 'Generacion'} ({target_shot_id} · {req.resolution})"

        def worker(on_progress, cancel_event):
            try:
                res = wan2gp.run_queue(
                    tasks=tasks,
                    queue_zip=queue_zip,
                    output_dir=out_dir,
                    log_path=log_path,
                    dry_run=req.dry_run,
                    release_llm_gpu=req.release_llm_gpu,
                    llama_manager=llama_mgr,
                    on_progress=on_progress,
                )
                if cancel_event.is_set():
                    store.update_wan2gp_job(run_id, status="cancelled", error_message="Detenido por el usuario")
                    raise JobCancelledError("Tarea detenida por el usuario.")
                store.update_wan2gp_job(run_id, status="completed", result_files=res["result_files"])
                if not req.dry_run and res["result_files"]:
                    for b in store.get_beats_with_shots(project_id):
                        for sh in b.shots:
                            if req.shot_id and sh.shot_id != req.shot_id:
                                continue
                            if any(f"_{sh.shot_id}" in Path(f).name for f in res["result_files"]) and sh.status != ShotStatus.LOCKED:
                                if sh.video_status != "pending":
                                    upd = sh.model_copy(deep=True)
                                    upd.video_status = "pending"
                                    store.save_new_shot_version(project_id, upd)
                on_progress(
                    {
                        "stage": "done",
                        "message": f"Wan2GP finalizado ({len(res['result_files'])} archivo/s generados en {res['elapsed_seconds']}s).",
                        "percent": 100,
                    }
                )
            except JobCancelledError:
                store.update_wan2gp_job(run_id, status="cancelled", error_message="Detenido por el usuario")
                raise
            except Exception as exc:
                if cancel_event.is_set():
                    store.update_wan2gp_job(run_id, status="cancelled", error_message="Detenido por el usuario")
                    raise JobCancelledError("Tarea detenida por el usuario.") from exc
                store.update_wan2gp_job(run_id, status="error", error_message=str(exc))
                raise

        def cancel_wgp() -> None:
            wan2gp.cancel()
            store.update_wan2gp_job(run_id, status="cancelled", error_message="Detenido por el usuario")

        return _start_job(project_id, title, worker, on_cancel=cancel_wgp)

    # ------------------------------------------------------------------
    # Fase 6: Referencias visuales, storyboards y Flux 3 Klein 5.6B
    # ------------------------------------------------------------------

    @app.get("/api/media")
    def get_media(path: str) -> FileResponse:
        """Sirve imagenes y videos locales dentro de `out/` con MIME explicito y soporte Range."""
        out_root = Path("out").resolve()
        candidate = Path(path).resolve()
        try:
            candidate.relative_to(out_root)
        except ValueError as exc:
            raise HTTPException(status_code=403, detail="Ruta fuera de out/ no permitida.") from exc
        mime_map = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
            ".mp4": "video/mp4",
            ".webm": "video/webm",
            ".mov": "video/quicktime",
        }
        ext = candidate.suffix.lower()
        if not candidate.is_file() or ext not in mime_map:
            raise HTTPException(status_code=404, detail="Archivo multimedia no encontrado.")
        return FileResponse(candidate, media_type=mime_map[ext])

    @app.post("/api/projects/{project_id}/assets/upload")
    def upload_asset(project_id: str, req: UploadAssetRequest) -> dict:
        """Guarda una imagen de referencia (desde PC o celular) y la vincula a biblia o toma."""
        try:
            store.get_project(project_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        raw_b64 = req.data_base64.split(",", 1)[-1]
        try:
            img_bytes = base64.b64decode(raw_b64)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Base64 invalido: {exc}") from exc

        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(req.filename).name)
        ext = Path(safe_name).suffix.lower()
        if ext not in {".png", ".jpg", ".jpeg", ".webp"}:
            safe_name = f"{Path(safe_name).stem}.png"

        asset_id = f"asset-{uuid.uuid4().hex[:8]}"
        sub_folder = "first_frames" if (req.shot_id and req.slot in ("first_frame", "last_frame")) else "refs"
        assets_dir = Path("out") / project_id / sub_folder
        assets_dir.mkdir(parents=True, exist_ok=True)
        dest = (assets_dir / f"{asset_id}_{safe_name}").resolve()
        dest.write_bytes(img_bytes)

        ref = ReferenceAsset(
            asset_id=asset_id,
            entity_id=req.entity_id,
            kind=req.kind,
            path=str(dest),
        )

        # Vincular a biblia si se indico scene_id / entity_id
        if req.scene_id:
            bibles = {b.scene_id: b for b in store.get_latest_bibles(project_id)}
            bible = bibles.get(req.scene_id)
            if bible:
                cloned = bible.model_copy(deep=True)
                cloned.visual_references = [
                    r for r in cloned.visual_references if not (req.entity_id and r.entity_id == req.entity_id)
                ] + [ref]
                store.save_bible(project_id, cloned)

        # Vincular a toma especifica si se indico shot_id
        if req.shot_id:
            sh = store.get_shot(project_id, req.shot_id)
            if sh.status == ShotStatus.LOCKED:
                raise HTTPException(status_code=409, detail="La toma esta bloqueada (locked).")
            updated = sh.model_copy(deep=True)
            if req.slot == "first_frame":
                updated.first_frame = str(dest)
            elif req.slot == "last_frame":
                updated.last_frame = str(dest)
            else:
                updated.reference_assets = [r for r in updated.reference_assets if r.asset_id != asset_id] + [ref]
            store.save_new_shot_version(project_id, updated)

        return {"asset": ref.model_dump(), "media_url": f"/api/media?path={dest}"}

    @app.post("/api/projects/{project_id}/wan2gp/generate-assets")
    def generate_flux3_assets(project_id: str, req: GenerateAssetsRequest) -> dict:
        """Genera fichas de assets con Flux 3 Klein 5.6B (todas las pendientes o UNA entidad con nueva semilla)."""
        import random

        try:
            proj = store.get_project(project_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if wan2gp.is_running():
            raise HTTPException(status_code=409, detail="Ya hay una ejecucion de Wan2GP en curso.")

        bibles = store.get_latest_bibles(project_id)
        effective_seed = req.seed if req.seed is not None else (random.randint(1, 2_147_483_647) if req.entity_id else None)
        tasks = build_flux3_asset_tasks(
            proj,
            bibles,
            entity_id=req.entity_id,
            seed=effective_seed,
        )
        if not tasks:
            raise HTTPException(
                status_code=400,
                detail="No hay entidades pendientes en la biblia (o el entity_id no existe).",
            )

        run_id = f"flux3-{uuid.uuid4().hex[:8]}"
        proj_out = Path("out") / project_id
        queue_zip = proj_out / "jobs" / f"{run_id}_queue.zip"
        out_dir = proj_out / "refs"
        log_path = proj_out / "jobs" / f"{run_id}.log"

        store.create_wan2gp_job(
            job_id=run_id,
            project_id=project_id,
            shot_id=req.entity_id or "ASSETS-FLUX3",
            shot_version=None,
            mode="flux3_klein",
            resolution="1024x1024",
            dry_run=req.dry_run,
            queue_zip_path=str(queue_zip),
            output_dir=str(out_dir),
            log_path=str(log_path),
        )

        def worker(on_progress, cancel_event):
            try:
                res = wan2gp.run_queue(
                    tasks=tasks,
                    queue_zip=queue_zip,
                    output_dir=out_dir,
                    log_path=log_path,
                    dry_run=req.dry_run,
                    release_llm_gpu=req.release_llm_gpu,
                    llama_manager=llama_mgr,
                    on_progress=on_progress,
                )
                if cancel_event.is_set():
                    store.update_wan2gp_job(run_id, status="cancelled", error_message="Detenido por el usuario")
                    raise JobCancelledError("Tarea detenida por el usuario.")
                if not req.dry_run and res["result_files"]:
                    for bible in store.get_latest_bibles(project_id):
                        changed = False
                        cloned = bible.model_copy(deep=True)
                        for ent in cloned.entities:
                            if req.entity_id and ent.id != req.entity_id:
                                continue
                            needle = f"_asset_{ent.id}"
                            matched = next((f for f in res["result_files"] if needle in Path(f).name), None)
                            if matched:
                                ref = ReferenceAsset(
                                    asset_id=f"flux3-{ent.id}-{uuid.uuid4().hex[:4]}",
                                    entity_id=ent.id,
                                    kind=ent.kind,
                                    path=matched,
                                )
                                cloned.visual_references = [
                                    r for r in cloned.visual_references if r.entity_id != ent.id
                                ] + [ref]
                                changed = True
                        if changed:
                            store.save_bible(project_id, cloned)

                store.update_wan2gp_job(run_id, status="completed", result_files=res["result_files"])
                on_progress(
                    {
                        "stage": "done",
                        "message": f"Flux 3 Klein 5.6B listo ({len(res['result_files'])} ficha/s generadas y vinculadas).",
                        "percent": 100,
                    }
                )
            except JobCancelledError:
                store.update_wan2gp_job(run_id, status="cancelled", error_message="Detenido por el usuario")
                raise
            except Exception as exc:
                if cancel_event.is_set():
                    store.update_wan2gp_job(run_id, status="cancelled", error_message="Detenido por el usuario")
                    raise JobCancelledError("Tarea detenida por el usuario.") from exc
                store.update_wan2gp_job(run_id, status="error", error_message=str(exc))
                raise

        def cancel_assets() -> None:
            wan2gp.cancel()
            store.update_wan2gp_job(run_id, status="cancelled", error_message="Detenido por el usuario")

        title = (
            f"Flux 3 Klein — Regenerar ficha {req.entity_id} (seed {effective_seed})"
            if req.entity_id
            else f"Flux 3 Klein 5.6B ({len(tasks)} fichas de assets)"
        )
        return _start_job(project_id, title, worker, on_cancel=cancel_assets)

    @app.post("/api/projects/{project_id}/wan2gp/generate-first-frames")
    def generate_flux3_first_frames(project_id: str, req: GenerateAssetsRequest) -> dict:
        """Paso 2: Genera first frames con Flux 3 Klein 5.6B (todas las tomas nuevas o UNA toma con nueva semilla)."""
        import random

        try:
            proj = store.get_project(project_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if wan2gp.is_running():
            raise HTTPException(status_code=409, detail="Ya hay una ejecucion de Wan2GP en curso.")

        bibles = store.get_latest_bibles(project_id)
        beats = store.get_beats_with_shots(project_id)
        effective_seed = req.seed if req.seed is not None else (random.randint(1, 2_147_483_647) if req.shot_id else None)
        tasks = build_flux3_first_frame_tasks(
            proj,
            bibles,
            beats,
            shot_id=req.shot_id,
            only_unapproved=req.only_unapproved,
            seed=effective_seed,
        )
        if not tasks:
            raise HTTPException(
                status_code=400,
                detail="No hay tomas nuevas (`new_shot`) sin aprobar o pendientes de first frame.",
            )

        run_id = f"ff3-{uuid.uuid4().hex[:8]}"
        proj_out = Path("out") / project_id
        queue_zip = proj_out / "jobs" / f"{run_id}_queue.zip"
        out_dir = proj_out / "first_frames"
        log_path = proj_out / "jobs" / f"{run_id}.log"

        store.create_wan2gp_job(
            job_id=run_id,
            project_id=project_id,
            shot_id=req.shot_id or "FIRST-FRAMES-FLUX3",
            shot_version=None,
            mode="flux3_klein",
            resolution="832x480",
            dry_run=req.dry_run,
            queue_zip_path=str(queue_zip),
            output_dir=str(out_dir),
            log_path=str(log_path),
        )

        def worker(on_progress, cancel_event):
            try:
                res = wan2gp.run_queue(
                    tasks=tasks,
                    queue_zip=queue_zip,
                    output_dir=out_dir,
                    log_path=log_path,
                    dry_run=req.dry_run,
                    release_llm_gpu=req.release_llm_gpu,
                    llama_manager=llama_mgr,
                    on_progress=on_progress,
                )
                if cancel_event.is_set():
                    store.update_wan2gp_job(run_id, status="cancelled", error_message="Detenido por el usuario")
                    raise JobCancelledError("Tarea detenida por el usuario.")
                if not req.dry_run and res["result_files"]:
                    for beat in store.get_beats_with_shots(project_id):
                        for sh in beat.shots:
                            if req.shot_id and sh.shot_id != req.shot_id:
                                continue
                            needle = f"_{sh.shot_id}_firstframe"
                            matched = next((f for f in res["result_files"] if needle in Path(f).name), None)
                            if matched and sh.status != ShotStatus.LOCKED:
                                upd = sh.model_copy(deep=True)
                                upd.first_frame = matched
                                upd.first_frame_status = "pending"
                                if effective_seed is not None:
                                    upd.seed_hint = effective_seed
                                store.save_new_shot_version(project_id, upd)

                store.update_wan2gp_job(run_id, status="completed", result_files=res["result_files"])
                on_progress(
                    {
                        "stage": "done",
                        "message": f"Paso 2 listo — {len(res['result_files'])} first frame(s) vinculados al storyboard.",
                        "percent": 100,
                    }
                )
            except JobCancelledError:
                store.update_wan2gp_job(run_id, status="cancelled", error_message="Detenido por el usuario")
                raise
            except Exception as exc:
                if cancel_event.is_set():
                    store.update_wan2gp_job(run_id, status="cancelled", error_message="Detenido por el usuario")
                    raise JobCancelledError("Tarea detenida por el usuario.") from exc
                store.update_wan2gp_job(run_id, status="error", error_message=str(exc))
                raise

        def cancel_ff() -> None:
            wan2gp.cancel()
            store.update_wan2gp_job(run_id, status="cancelled", error_message="Detenido por el usuario")

        title = (
            f"Flux 3 Klein — Regenerar First Frame {req.shot_id} (seed {effective_seed})"
            if req.shot_id
            else (
                f"Flux 3 Klein — Regenerar {len(tasks)} First Frames no aprobados"
                if req.only_unapproved
                else f"Paso 2 — Flux 3 Klein First Frames ({len(tasks)} tomas nuevas)"
            )
        )
        return _start_job(project_id, title, worker, on_cancel=cancel_ff)

    return app
