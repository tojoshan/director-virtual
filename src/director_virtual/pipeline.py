"""Pipeline por etapas de Director Virtual (PRD v0.3 seccion 11).

Etapas:
1. Segmentacion (escenas y beats con source_span)
2. Analisis (Paso A: intencion, info visual, biblia, restricciones - sin prompts)
3. Plan de cobertura (Paso B: lista ordenada de tomas con proposito, escala, angulo, duracion)
4. Detalle de toma (una llamada por toma con biblia relevante y resumen previo)
5. Validacion determinista (codigo)
6. Compilacion de prompt (con descriptores canonicos literales de la biblia)

Cada etapa persiste su resultado en JSON dentro de `work_dir` para permitir
reanudacion sin repetir etapas previas si una llamada falla.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable


class JobCancelledError(RuntimeError):
    """Lanzada cuando el usuario detiene una tarea en curso."""

from director_virtual.llm_provider import LLMCallMetrics, LLMProvider
from director_virtual.schemas import (
    BeatOutput,
    ContinuityBible,
    ContinuityBibleRef,
    DirectionStyle,
    DirectorPreferences,
    Shot,
    ShotStatus,
    SourceSpan,
    Stage1SegmentationResult,
    Stage2AnalysisResult,
    Stage3CoveragePlanResult,
    Stage4ShotDetailResult,
    Stage6CompiledPromptResult,
    VideoPrompt,
)
from director_virtual.validator import (
    ValidationReport,
    split_shot_to_clip_limit,
    validate_beat_output,
)

# ---------------------------------------------------------------------------
# System prompts base (PRD v0.3 seccion 5 y 13)
# ---------------------------------------------------------------------------

SYSTEM_STAGE1 = (
    "Eres un supervisor de guion cinematografico. Segmenta prosa literaria en escenas y beats dramaticos. "
    "Detecta cambios reales de lugar, tiempo, personajes o accion. NO trates cada oracion como una toma y "
    "NO dupliques el mismo texto en dos beats solapados: un parrafo breve con un unico momento dramatico es 1 solo beat. "
    "El campo `excerpt` debe copiar literalmente un fragmento continuo del texto original. "
    "Si faltan datos visuales esenciales, anotalos en `open_assumptions` sin inventar hechos contradictorios. "
    "Responde en espanol."
)

SYSTEM_STAGE2 = (
    "Eres un director audiovisual en fase de ANALISIS (Paso A). "
    "Interpreta la intencion dramatica y emocional del beat sin escribir prompts de video todavia. "
    "Define que informacion visual necesita el espectador y crea entidades de biblia de continuidad "
    "(CHAR-*, LOC-*, PROP-*) con descripciones canonicas cortas, concretas y estables (edad aparente, "
    "vestuario, espacio, utileria, iluminacion, eje de accion y direccion de mirada). "
    "Clasifica estructuras arquitectonicas, cabinas, vehiculos y espacios como `location` (LOC-*), reservando `prop` (PROP-*) solo para objetos pequenos/manipulables. "
    "NO crees entidades duplicadas tipo `CHAR-01-STATE` para simples estados emocionales o expresiones faciales "
    "(eso va en la accion de cada toma); crea una variante solo si cambia fisicamente el vestuario, la edad o el aspecto. "
    "Respeta con precision la temporalidad y edad implicita de los personajes sin confundir lugares o "
    "recuerdos del pasado con el presente, y no inventes dialogos ni hechos que contradigan el texto. Responde en espanol."
)

SYSTEM_STAGE3 = (
    "Eres un director de cine disenando la COBERTURA de tomas (Paso B). "
    "Reglas obligatorias: "
    "(1) Define libremente la cantidad exacta de tomas que la narrativa, las acciones y el ritmo realmente necesiten "
    "(pueden ser pocas en un instante breve e intimo o muchas en una secuencia compleja); nunca fuerces un numero fijo, "
    "ni conviertas cada frase en una toma, ni reduzcas un beat complejo a una sola toma. "
    "(2) Usa cortes entre tomas como recurso normal; no propongas un movimiento continuo imposible ni repitas planos redundantes. "
    "(3) Varia escalas y angulos con intencion narrativa; cada inserto/detalle debe revelar o reforzar algo. "
    "(4) Decide libremente la duracion exacta de cada plano segun su ritmo dramatico (lo habitual por clip individual es 4 a 14 segundos, "
    "pero si un plano sostenido necesita mas tiempo proponelo sin limite: el sistema lo extendera automaticamente encadenando clips con continuidad de video). "
    "(5) Justifica el ritmo total frente a la duracion objetivo. Responde en espanol."
)

SYSTEM_STAGE4 = (
    "Eres un director de fotografia y puesta en escena detallando UNA toma especifica. "
    "Describe lo que ve el espectador en presente y concreto. "
    "Reglas criticas: "
    "(1) Separa estrictamente `camera_movement` (movimiento de camara con motivacion narrativa) "
    "de `subject_movement` (movimiento fisico del personaje u objeto dentro del cuadro). "
    "No confundas travelling, dolly, paneo, tilt ni zoom. "
    "(2) Detalla SIEMPRE en `composition` y `visual_description` la posicion fisica exacta, orientacion y geometria espacial "
    "de cada objeto/personaje/vehiculo respecto a la camara y al entorno (por ejemplo: vehiculo alineado paralelo dentro del carril "
    "apuntando hacia el punto de fuga con la parte trasera hacia la camara; personaje ubicado en tercio izquierdo mirando hacia la derecha; "
    "si hay una fila de vehiculos o personas, especifica explicita y obligatoriamente que TODOS apuntan en la misma direccion exacta "
    "de circulacion —trompa con cola, todos mirando hacia la cabina o todos alejandose—, nunca en direcciones opuestas dentro del mismo carril; "
    "mantene escalas realistas, contacto firme con el suelo y sombras consistentes en una sola direccion). "
    "(3) Si propones un objeto o detalle inferido no explicito en el texto, registralo en `invented_elements` con approved=false. "
    "(4) Incluye en `soundscape` el sonido ambiente y foley fisico concreto de esta toma (en ingles breve, sin voces ni musica). "
    "Responde en espanol."
)

SYSTEM_STAGE6 = (
    "You are a video prompt compiler for MiniMax H3 (independent 4-14s clips at 24fps) and Flux 3 Klein first frames. "
    "STRICT RULES: "
    "(1) Write `text` STRICTLY in the requested output language (`en` = English, `es` = Spanish). "
    "(2) NEVER include internal IDs such as CHAR-1, LOC-1, PROP-2, or markdown labels in `text`; weave the canonical descriptions naturally into the prose. "
    "(3) One main visual event per clip, concrete and affirmative, 60-110 words, no stacked empty adjectives. "
    "(4) ALWAYS specify exact physical placement, orientation, and spatial/directional coherence of EVERY subject and vehicle relative to the camera and environment: "
    "state whether fronts/windshields or rears/taillights face the camera; for traffic or queues, explicitly state that ALL vehicles in the same lane (lead car AND every car behind it) "
    "are aligned straight and parallel facing the EXACT SAME travel direction nose-to-tail (never sideways, never facing opposite directions in the same lane); "
    "keep realistic scale, grounded ground contact, and uniform shadow direction. "
    "(5) Order: subject + exact physical position/orientation, action, environment, camera, lighting and atmosphere."
)


STYLE_DIRECTIVES: dict[str, str] = {
    DirectionStyle.CLASICO.value: (
        "Enfoque CLASICO: cobertura clara y equilibrada (establecimiento -> plano medio -> plano/contraplano -> detalle), "
        "camara motivada y transparente, prioridad en claridad narrativa."
    ),
    DirectionStyle.CONTEMPLATIVO.value: (
        "Enfoque CONTEMPLATIVO: planos sostenidos y largos (6-10s), camara mayormente fija o paneos/dollys casi imperceptibles, "
        "uso de espacio negativo, atmosfera y silencios visuales."
    ),
    DirectionStyle.DINAMICO.value: (
        "Enfoque DINAMICO: ritmo mas agil (4-6s por clip), cortes precisos sobre la accion, "
        "mayor contraste de escalas y movimientos de camara con energia (tracking, handheld, dolly)."
    ),
    DirectionStyle.SUBJETIVO.value: (
        "Enfoque SUBJETIVO: prioridad en POV, planos cercanos, over-the-shoulder, insertos sensoriales "
        "y encuadres que reflejen la psicologia interna del personaje."
    ),
}


@dataclass
class PipelineConfig:
    project_id: str = "project-001"
    clip_duration_min: float = 4.0  # MiniMax H3: minimo recomendado por clip
    clip_duration_limit: float = 14.0  # Ventana por clip individual; planos mayores se extienden automaticamente con continue_last_video
    target_total_duration: float | None = None
    prompt_language: str = "en"
    target_model: str = "minimax_h3"
    direction_style: str = DirectionStyle.CLASICO.value
    preferences: DirectorPreferences | None = None
    temperature: float = 0.3
    seed: int | None = 42
    max_retries: int = 2
    use_llm_prompt_compiler: bool = True


@dataclass
class PipelineRunResult:
    source_text: str
    segmentation: Stage1SegmentationResult
    bibles: list[ContinuityBible] = field(default_factory=list)
    beats: list[BeatOutput] = field(default_factory=list)
    validations: dict[str, ValidationReport] = field(default_factory=dict)
    metrics: list[LLMCallMetrics] = field(default_factory=list)


def _locate_span(full_text: str, excerpt: str) -> SourceSpan:
    idx = full_text.find(excerpt)
    if idx != -1:
        return SourceSpan(start=idx, end=idx + len(excerpt))
    # Fallback insensible a espacios extremos
    stripped = excerpt.strip()
    idx = full_text.find(stripped)
    if idx != -1:
        return SourceSpan(start=idx, end=idx + len(stripped))
    return SourceSpan(start=0, end=len(full_text))


def _load_or_run(
    cache_path: Path | None,
    model_cls: type,
    runner,
    metrics_list: list[LLMCallMetrics],
):
    if cache_path and cache_path.exists():
        return model_cls.model_validate_json(cache_path.read_text(encoding="utf-8"))
    result, metric = runner()
    metrics_list.append(metric)
    if cache_path:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(result.model_dump_json(indent=2), encoding="utf-8")
    return result


def _sanitize_leaked_bible_ids(text: str, bible: ContinuityBible | None) -> str:
    """Reemplaza automaticamente cualquier ID interno (CHAR-*, LOC-*, PROP-*) filtrado en el prompt."""
    if not bible or not text:
        return text
    cleaned = text
    for ent in sorted(bible.entities, key=lambda e: len(e.id), reverse=True):
        if ent.id in cleaned:
            cleaned = cleaned.replace(f"({ent.id})", "").replace(f"[{ent.id}]", "")
            cleaned = cleaned.replace(ent.id, ent.canonical_description)
    return " ".join(cleaned.split())


def _compile_prompt_deterministic(shot: Shot, bible: ContinuityBible, language: str) -> VideoPrompt:
    """Compilador determinista de respaldo que inyecta descripciones canonicas literales."""
    emap = bible.entity_map()
    canonical_parts = [emap[eid].canonical_description for eid in shot.bible_entity_ids if eid in emap]
    parts = []
    if canonical_parts:
        parts.append(" ".join(canonical_parts))
    parts.append(shot.visual_description)
    if shot.subject_action and shot.subject_action.lower() not in ("ninguna", "none"):
        parts.append(shot.subject_action)
    parts.append(
        f"Shot size: {shot.shot_size.value}, angle: {shot.camera_angle.value}, "
        f"camera: {shot.camera_movement.type.value} ({shot.camera_movement.motivation})."
    )
    if shot.lighting_and_color:
        parts.append(shot.lighting_and_color)
    elif bible.time_and_lighting:
        parts.append(bible.time_and_lighting)
    return VideoPrompt(text=" ".join(p.strip() for p in parts if p and p.strip()), language=language, target_model=shot.video_prompt.target_model)


def run_staged_pipeline(
    source_text: str,
    provider: LLMProvider,
    config: PipelineConfig | None = None,
    work_dir: Path | None = None,
    on_progress: Callable[[dict], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> PipelineRunResult:
    """Ejecuta las 6 etapas del pipeline sobre un fragmento literario."""
    cfg = config or PipelineConfig()
    metrics: list[LLMCallMetrics] = []

    def check_cancel() -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise JobCancelledError("Tarea detenida por el usuario.")

    def emit(stage: str, message: str, percent: int) -> None:
        check_cancel()
        if on_progress:
            on_progress({"stage": stage, "message": message, "percent": max(0, min(100, percent))})

    # --- Etapa 1: Segmentacion ---
    emit("stage1_segmentation", "Etapa 1/6 — Segmentando narracion en escenas y beats...", 8)
    seg_cache = (work_dir / "stage1_segmentation.json") if work_dir else None
    segmentation: Stage1SegmentationResult = _load_or_run(
        seg_cache,
        Stage1SegmentationResult,
        lambda: provider.generate_structured(
            stage="stage1_segmentation",
            system_prompt=SYSTEM_STAGE1,
            user_prompt=(
                f"Segmenta el siguiente texto narrativo en escenas y beats:\n\n"
                f"<<<TEXTO>>>\n{source_text}\n<<<FIN>>>"
            ),
            response_model=Stage1SegmentationResult,
            temperature=cfg.temperature,
            seed=cfg.seed,
            max_retries=cfg.max_retries,
        ),
        metrics,
    )
    total_beats_est = sum(len(sc.beats) for sc in segmentation.scenes)
    emit(
        "stage1_done",
        f"Etapa 1/6 lista — {len(segmentation.scenes)} escena(s), {total_beats_est} beat(s).",
        18,
    )

    bibles: list[ContinuityBible] = []
    beats_out: list[BeatOutput] = []
    validations: dict[str, ValidationReport] = {}

    for s_idx, scene in enumerate(segmentation.scenes, start=1):
        scene_id = f"S{s_idx:02d}"
        bible = ContinuityBible(id=f"bible-{scene_id}", scene_id=scene_id, version=1)
        shot_counter = 0

        for b_idx, beat_draft in enumerate(scene.beats, start=1):
            beat_id = f"{scene_id}-B{b_idx:02d}"
            span = _locate_span(source_text, beat_draft.excerpt)

            # --- Etapa 2: Analisis (Paso A) ---
            emit("stage2_analysis", f"Etapa 2/6 — Analizando beat {beat_id} y armando biblia de continuidad...", 26)
            s2_cache = (work_dir / f"stage2_{beat_id}.json") if work_dir else None
            analysis: Stage2AnalysisResult = _load_or_run(
                s2_cache,
                Stage2AnalysisResult,
                lambda b=beat_draft, bib=bible: provider.generate_structured(
                    stage=f"stage2_analysis:{beat_id}",
                    system_prompt=SYSTEM_STAGE2,
                    user_prompt=(
                        f"Escena: {scene.title} | Lugar: {scene.location} | Momento: {scene.time_of_day}\n"
                        f"Biblia vigente:\n{bib.model_dump_json(indent=2)}\n\n"
                        f"Beat a analizar ({beat_id}):\n{b.excerpt}\n"
                        f"Resumen del segmentador: {b.summary}"
                    ),
                    response_model=Stage2AnalysisResult,
                    temperature=cfg.temperature,
                    seed=cfg.seed,
                    max_retries=cfg.max_retries,
                ),
                metrics,
            )

            # Actualizar biblia vigente con entidades nuevas sin duplicar IDs
            existing_ids = bible.entity_ids()
            for ent in analysis.entities:
                if ent.id not in existing_ids:
                    bible.entities.append(ent)
                    existing_ids.add(ent.id)
            if analysis.time_and_lighting:
                bible.time_and_lighting = analysis.time_and_lighting
            if analysis.blocking:
                bible.blocking = analysis.blocking
            if analysis.cinematic_continuity:
                bible.cinematic_continuity = analysis.cinematic_continuity

            # --- Etapa 3: Plan de cobertura (Paso B) ---
            emit(
                "stage3_coverage",
                f"Etapa 3/6 — Disenando plan de cobertura para {beat_id} ({len(bible.entities)} entidades en biblia)...",
                38,
            )
            s3_cache = (work_dir / f"stage3_{beat_id}.json") if work_dir else None
            target_info = f"{cfg.target_total_duration}s" if cfg.target_total_duration else "libre pero concisa"
            style_note = STYLE_DIRECTIVES.get(cfg.direction_style, STYLE_DIRECTIVES[DirectionStyle.CLASICO.value])
            prefs_note = (
                f"\nPreferencias explicitas del usuario:\n{cfg.preferences.to_prompt_block()}\n"
                if cfg.preferences
                else ""
            )
            plan: Stage3CoveragePlanResult = _load_or_run(
                s3_cache,
                Stage3CoveragePlanResult,
                lambda an=analysis, bib=bible, sn=style_note, pn=prefs_note: provider.generate_structured(
                    stage=f"stage3_coverage:{beat_id}",
                    system_prompt=SYSTEM_STAGE3,
                    user_prompt=(
                        f"Analisis del beat ({beat_id}):\n{an.model_dump_json(indent=2)}\n\n"
                        f"Enfoque de direccion solicitado: {sn}{pn}\n"
                        f"Entidades de biblia disponibles: {sorted(bib.entity_ids())}\n"
                        f"Duracion sugerida por clip individual: {cfg.clip_duration_min} a {cfg.clip_duration_limit}s (puedes proponer planos mas largos si la narrativa lo pide; se extenderan por continuidad en Wan2GP).\n"
                        f"Duracion objetivo: {target_info}.\n"
                        "Disena el plan de cobertura (lista ordenada de tomas)."
                    ),
                    response_model=Stage3CoveragePlanResult,
                    temperature=cfg.temperature,
                    seed=cfg.seed,
                    max_retries=cfg.max_retries,
                ),
                metrics,
            )

            # --- Etapa 4: Detalle de toma (una llamada por toma) ---
            built_shots: list[Shot] = []
            prev_summary_lines: list[str] = []
            planned_shots = sorted(plan.shots, key=lambda x: x.order)
            n_planned = max(len(planned_shots), 1)
            emit("stage3_done", f"Etapa 3/6 lista — {len(planned_shots)} toma(s) planificadas.", 46)

            for p_idx, item in enumerate(planned_shots, start=1):
                shot_counter += 1
                shot_id = f"{scene_id}-SH{shot_counter:03d}"
                pct_detail = 46 + int(((p_idx - 0.5) / n_planned) * 44)
                emit(
                    "stage4_detail",
                    f"Etapa 4/6 — Detallando toma {p_idx}/{len(planned_shots)} ({shot_id}: {item.shot_size.value})...",
                    pct_detail,
                )
                s4_cache = (work_dir / f"stage4_{shot_id}.json") if work_dir else None
                prev_ctx = "\n".join(prev_summary_lines[-4:]) if prev_summary_lines else "Ninguna (primera toma)."

                detail: Stage4ShotDetailResult = _load_or_run(
                    s4_cache,
                    Stage4ShotDetailResult,
                    lambda it=item, sid=shot_id, pctx=prev_ctx, bib=bible, an=analysis: provider.generate_structured(
                        stage=f"stage4_detail:{sid}",
                        system_prompt=SYSTEM_STAGE4,
                        user_prompt=(
                            f"Texto del beat:\n{beat_draft.excerpt}\n\n"
                            f"Intencion dramatica: {an.dramatic_intent}\n"
                            f"Biblia vigente:\n{bib.model_dump_json(indent=2)}\n\n"
                            f"Resumen de tomas previas:\n{pctx}\n\n"
                            f"Toma a detallar ({sid}):\n{it.model_dump_json(indent=2)}"
                        ),
                        response_model=Stage4ShotDetailResult,
                        temperature=cfg.temperature,
                        seed=cfg.seed,
                        max_retries=cfg.max_retries,
                    ),
                    metrics,
                )

                # Filtrar IDs de biblia validos para evitar referencias huerfanas
                valid_eids = [eid for eid in item.bible_entity_ids if eid in bible.entity_ids()]
                clip_dur = min(item.estimated_duration_seconds, cfg.clip_duration_limit)

                shot = Shot(
                    shot_id=shot_id,
                    scene_id=scene_id,
                    beat_id=beat_id,
                    source_span=None if item.is_invented_shot else span,
                    is_invented_shot=item.is_invented_shot,
                    order=item.order,
                    dramatic_purpose=item.dramatic_purpose,
                    visual_description=detail.visual_description,
                    subject_action=detail.subject_action,
                    shot_size=item.shot_size,
                    camera_angle=item.camera_angle,
                    camera_movement=detail.camera_movement,
                    subject_movement=detail.subject_movement,
                    estimated_duration_seconds=item.estimated_duration_seconds,
                    clip_duration_target_seconds=clip_dur,
                    transition=item.transition,
                    video_prompt=VideoPrompt(
                        text="PENDING_COMPILATION",
                        language=cfg.prompt_language,
                        target_model=cfg.target_model,
                    ),
                    status=ShotStatus.PROPOSED,
                    version=1,
                    bible_entity_ids=valid_eids,
                    bible_version_compiled=bible.version,
                    lens_and_focus=detail.lens_and_focus,
                    composition=detail.composition,
                    lighting_and_color=detail.lighting_and_color,
                    soundscape=detail.soundscape,
                    continuity_notes=detail.continuity_notes,
                    invented_elements=detail.invented_elements,
                )

                # Si estimated_duration excede clip_duration_limit, dividir (AC-11)
                if item.estimated_duration_seconds > cfg.clip_duration_limit:
                    shot.clip_duration_target_seconds = item.estimated_duration_seconds
                    parts = split_shot_to_clip_limit(shot, cfg.clip_duration_limit)
                else:
                    parts = [shot]

                for part in parts:
                    # --- Etapa 6: Compilacion de prompt ---
                    pct_prompt = 46 + int((p_idx / n_planned) * 44)
                    emit(
                        "stage6_prompt",
                        f"Etapa 6/6 — Compilando prompt de video {p_idx}/{len(planned_shots)} ({part.shot_id})...",
                        pct_prompt,
                    )
                    if cfg.use_llm_prompt_compiler:
                        s6_cache = (work_dir / f"stage6_{part.shot_id}.json") if work_dir else None
                        emap = bible.entity_map()
                        canon_lines = [
                            f"- {eid}: {emap[eid].canonical_description}"
                            for eid in part.bible_entity_ids
                            if eid in emap
                        ]
                        canon_block = "\n".join(canon_lines) if canon_lines else "(none)"
                        if cfg.prompt_language.lower().startswith("en"):
                            s6_user_prompt = (
                                f"Target language: English (en). You MUST write `text` 100% in English.\n"
                                f"Target video model: {cfg.target_model} ({part.clip_duration_target_seconds}s clip)\n"
                                f"Canonical bible descriptions (translate/weave faithfully, NEVER output internal IDs like CHAR-1/LOC-1/PROP-1):\n{canon_block}\n\n"
                                f"Shot details:\n"
                                f"- Shot size / angle: {part.shot_size.value}, {part.camera_angle.value}\n"
                                f"- Camera movement: {part.camera_movement.type.value} ({part.camera_movement.motivation})\n"
                                f"- Visual description: {part.visual_description}\n"
                                f"- Spatial composition & physical orientation: {part.composition or 'grounded natural alignment with camera and environment'}\n"
                                f"- Subject action: {part.subject_action}\n"
                                f"- Subject movement: {part.subject_movement}\n"
                                f"- Lighting / color: {part.lighting_and_color or bible.time_and_lighting or 'natural'}\n\n"
                                "Write one concise English paragraph (60 to 110 words) ready for video generation."
                            )
                        else:
                            s6_user_prompt = (
                                f"Idioma de salida: {cfg.prompt_language}. Escribe `text` 100% en ese idioma.\n"
                                f"Modelo objetivo: {cfg.target_model} (clip de {part.clip_duration_target_seconds}s)\n"
                                f"Descripciones canonicas de biblia (reutilizar literalmente, NUNCA imprimas IDs internos como CHAR-1/LOC-1):\n{canon_block}\n\n"
                                f"Datos de la toma:\n"
                                f"- Escala/angulo: {part.shot_size.value}, {part.camera_angle.value}\n"
                                f"- Camara: {part.camera_movement.type.value} ({part.camera_movement.motivation})\n"
                                f"- Descripcion visual: {part.visual_description}\n"
                                f"- Composicion espacial y orientacion fisica: {part.composition or 'alineacion fisica natural con camara y entorno'}\n"
                                f"- Accion del sujeto: {part.subject_action}\n"
                                f"- Movimiento del sujeto: {part.subject_movement}\n"
                                f"- Luz/color: {part.lighting_and_color or bible.time_and_lighting or 'natural'}\n\n"
                                "Escribe un unico parrafo conciso (60 a 110 palabras) listo para generar el clip."
                            )
                        compiled: Stage6CompiledPromptResult = _load_or_run(
                            s6_cache,
                            Stage6CompiledPromptResult,
                            lambda p=part, up=s6_user_prompt: provider.generate_structured(
                                stage=f"stage6_prompt:{p.shot_id}",
                                system_prompt=SYSTEM_STAGE6,
                                user_prompt=up,
                                response_model=Stage6CompiledPromptResult,
                                temperature=cfg.temperature,
                                seed=cfg.seed,
                                max_tokens=512,
                                max_retries=cfg.max_retries,
                            ),
                            metrics,
                        )
                        part.video_prompt = VideoPrompt(
                            text=_sanitize_leaked_bible_ids(compiled.text, bible),
                            language=compiled.language or cfg.prompt_language,
                            target_model=cfg.target_model,
                        )
                    else:
                        part.video_prompt = _compile_prompt_deterministic(part, bible, cfg.prompt_language)

                    built_shots.append(part)
                    prev_summary_lines.append(
                        f"- {part.shot_id} ({part.shot_size.value}, {part.camera_angle.value}): {part.visual_description}"
                    )

            # Reenumerar ordenes contiguos 1..N tras posibles divisiones
            for idx, sh in enumerate(built_shots, start=1):
                sh.order = idx

            beat_output = BeatOutput(
                project_id=cfg.project_id,
                scene_id=scene_id,
                beat_id=beat_id,
                source_span=span,
                source_text=beat_draft.excerpt,
                dramatic_intent=analysis.dramatic_intent,
                continuity_bible_ref=ContinuityBibleRef(id=bible.id, version=bible.version),
                shots=built_shots,
                open_assumptions=list(dict.fromkeys(segmentation.open_assumptions + analysis.open_assumptions)),
            )

            # --- Etapa 5: Validacion determinista ---
            emit("stage5_validation", f"Etapa 5/6 — Validando continuidad y duraciones de {beat_id}...", 95)
            val_report = validate_beat_output(
                beat_output,
                bible,
                clip_duration_min=cfg.clip_duration_min,
                clip_duration_limit=cfg.clip_duration_limit,
                target_total_duration=cfg.target_total_duration,
            )
            validations[beat_id] = val_report
            beats_out.append(beat_output)

        bibles.append(bible)

    emit("done", f"Completado — {sum(len(b.shots) for b in beats_out)} toma(s) listas.", 100)
    return PipelineRunResult(
        source_text=source_text,
        segmentation=segmentation,
        bibles=bibles,
        beats=beats_out,
        validations=validations,
        metrics=metrics,
    )


def regenerate_single_shot(
    *,
    shot: Shot,
    beat_text: str,
    dramatic_intent: str,
    bible: ContinuityBible,
    provider: LLMProvider,
    instruction: str = "Propone una alternativa distinta manteniendo la continuidad.",
    config: PipelineConfig | None = None,
    on_progress: Callable[[dict], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> tuple[Shot, list[LLMCallMetrics]]:
    """Regenera UNA sola toma manteniendo la biblia y el resto de la secuencia (AC-07)."""
    cfg = config or PipelineConfig()
    metrics: list[LLMCallMetrics] = []

    if cancel_event is not None and cancel_event.is_set():
        raise JobCancelledError("Tarea detenida por el usuario.")
    if on_progress:
        on_progress({"stage": "regen_detail", "message": f"Regenerando detalle de {shot.shot_id}...", "percent": 30})

    detail, m4 = provider.generate_structured(
        stage=f"regen_detail:{shot.shot_id}",
        system_prompt=SYSTEM_STAGE4,
        user_prompt=(
            f"Texto del beat:\n{beat_text}\n\n"
            f"Intencion dramatica: {dramatic_intent}\n"
            f"Biblia vigente:\n{bible.model_dump_json(indent=2)}\n\n"
            f"Toma actual a reemplazar ({shot.shot_id}):\n"
            f"- Escala/angulo: {shot.shot_size.value}, {shot.camera_angle.value}\n"
            f"- Proposito: {shot.dramatic_purpose}\n"
            f"- Descripcion anterior: {shot.visual_description}\n"
            f"- Camara anterior: {shot.camera_movement.type.value} ({shot.camera_movement.motivation})\n\n"
            f"Instruccion del usuario para esta alternativa:\n{instruction}"
        ),
        response_model=Stage4ShotDetailResult,
        temperature=min(cfg.temperature + 0.2, 0.9),
        seed=None,  # variar semilla para producir alternativa real
        max_retries=cfg.max_retries,
    )
    metrics.append(m4)

    updated = shot.model_copy(deep=True)
    updated.visual_description = detail.visual_description
    updated.subject_action = detail.subject_action
    updated.camera_movement = detail.camera_movement
    updated.subject_movement = detail.subject_movement
    updated.lens_and_focus = detail.lens_and_focus
    updated.composition = detail.composition
    updated.lighting_and_color = detail.lighting_and_color
    updated.soundscape = detail.soundscape
    updated.continuity_notes = detail.continuity_notes
    updated.invented_elements = detail.invented_elements
    updated.status = ShotStatus.PROPOSED
    updated.bible_version_compiled = bible.version

    if cfg.use_llm_prompt_compiler:
        if cancel_event is not None and cancel_event.is_set():
            raise JobCancelledError("Tarea detenida por el usuario.")
        if on_progress:
            on_progress({"stage": "regen_prompt", "message": f"Compilando nuevo prompt para {updated.shot_id}...", "percent": 75})
        emap = bible.entity_map()
        canon_lines = [
            f"- {eid}: {emap[eid].canonical_description}"
            for eid in updated.bible_entity_ids
            if eid in emap
        ]
        canon_block = "\n".join(canon_lines) if canon_lines else "(none)"
        compiled, m6 = provider.generate_structured(
            stage=f"regen_prompt:{updated.shot_id}",
            system_prompt=SYSTEM_STAGE6,
            user_prompt=(
                f"Target language: {cfg.prompt_language}. Write `text` 100% in that language.\n"
                f"Target video model: {cfg.target_model} ({updated.clip_duration_target_seconds}s clip)\n"
                f"Canonical bible descriptions (NEVER output internal IDs like CHAR-1/LOC-1):\n{canon_block}\n\n"
                f"Shot details:\n"
                f"- Shot size / angle: {updated.shot_size.value}, {updated.camera_angle.value}\n"
                f"- Camera movement: {updated.camera_movement.type.value} ({updated.camera_movement.motivation})\n"
                f"- Visual description: {updated.visual_description}\n"
                f"- Subject action: {updated.subject_action}\n"
                f"- Subject movement: {updated.subject_movement}\n"
                f"- Lighting / color: {updated.lighting_and_color or bible.time_and_lighting or 'natural'}\n\n"
                "Write one concise paragraph (60 to 110 words) ready for video generation."
            ),
            response_model=Stage6CompiledPromptResult,
            temperature=cfg.temperature,
            seed=None,
            max_tokens=512,
            max_retries=cfg.max_retries,
        )
        metrics.append(m6)
        updated.video_prompt = VideoPrompt(
            text=_sanitize_leaked_bible_ids(compiled.text, bible),
            language=compiled.language or cfg.prompt_language,
            target_model=cfg.target_model,
        )
    else:
        updated.video_prompt = _compile_prompt_deterministic(updated, bible, cfg.prompt_language)

    return updated, metrics
