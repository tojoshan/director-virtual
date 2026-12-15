r"""Compilador de prompts y exportador de cola JSON para Wan2GP (Fase 4).

Valores y reglas verificados directamente contra la instalacion local en `X:\Wan2GP`:
- Video por defecto: `minimax_h3_singularity_v2` (MiniMax H3 Singularity V2 Ref2VA 33B) a 480p (`832x480`)
- Acelerador por defecto: `Lightx2v Ref2V Fusion 8 Steps v1.0`
  (`minimax_h3_lightx2v_ref2v_turbo_fusion_8step_v1.0_lite_r32_bf16.safetensors`,
   8 steps, guidance_scale=1, flow_shift=12, sample_solver="euler")
- `prompt_enhancer`: `""` (desactivado para evitar que Wan2GP cargue Qwen cuando Director Virtual ya compila el prompt)
- Imagenes de referencia / fichas de assets / first frames: `flux3_klein` (Flux 3 Klein 5.6B, 16 steps, guidance_scale=1, image_mode=1)
- Reglas de prompt MiniMax H3: extraidas de `X:\Wan2GP\models\minimax_h3\prompt_enhancer.py`
  (6 secciones para Ref2VA, 4 secciones para Singularity T2V, sin lineas en blanco internas).
"""

from __future__ import annotations

import json
import re
from typing import Literal

from director_virtual.schemas import (
    BeatOutput,
    BibleEntity,
    CameraMovementType,
    ContinuityBible,
    Shot,
    ShotStatus,
)
from director_virtual.store import ProjectRecord

# ---------------------------------------------------------------------------
# Constantes verificadas contra X:\Wan2GP
# ---------------------------------------------------------------------------

MINIMAX_H3_DEFAULT_MODEL_TYPE = "minimax_h3_singularity_v2"
MINIMAX_H3_BASE_MODEL_TYPE = "minimax_h3_ref2va"
MINIMAX_H3_FUSION_8STEP_LORA = (
    "https://huggingface.co/DeepBeepMeep/MiniMax-H3/resolve/main/loras/"
    "minimax_h3_lightx2v_ref2v_turbo_fusion_8step_v1.0_lite_r32_bf16.safetensors"
)
MINIMAX_H3_MODEL_SPECS: dict[str, dict] = {
    "minimax_h3_singularity_v2": {
        "base_model_type": "minimax_h3_ref2va",
        "use_fusion_lora": True,
        "sliding_window_size": 192,
    },
    "minimax_h3_singularity_v2_pruned": {
        "base_model_type": "minimax_h3_ref2va_pruned",
        "use_fusion_lora": True,
        "sliding_window_size": 362,
    },
    "minimax_h3_ref2va_pruned_pdd": {
        "base_model_type": "minimax_h3_ref2va_pruned",
        "use_fusion_lora": False,  # PDD ya trae destilacion nativa de 8 pasos (no usa Lightx2v LoRA)
        "sliding_window_size": 362,
    },
}
FLUX_KLEIN_DEFAULT_MODEL_TYPE = "flux3_klein"
FLUX_KLEIN_DEFAULT_STEPS = 16
WAN2GP_SETTINGS_VERSION = 2.83

ASPECT_TO_480P: dict[str, str] = {
    "16:9": "832x480",
    "9:16": "480x832",
    "1:1": "640x640",
    "4:3": "640x480",
}

CAMERA_GLOSSARY_H3: dict[str, str] = {
    CameraMovementType.STATIC.value: "The camera remains completely static on a locked tripod",
    CameraMovementType.PAN.value: "The camera performs a smooth horizontal pan",
    CameraMovementType.SLOW_PAN.value: "The camera performs a slow, deliberate horizontal pan",
    CameraMovementType.TILT.value: "The camera tilts smoothly vertically",
    CameraMovementType.TRACKING.value: "The camera tracks smoothly alongside the subject",
    CameraMovementType.DOLLY_IN.value: "The camera pushes forward in a slow, steady dolly-in",
    CameraMovementType.DOLLY_OUT.value: "The camera pulls back in a steady dolly-out",
    CameraMovementType.CRANE.value: "The camera rises smoothly on a crane",
    CameraMovementType.HANDHELD.value: "A subtle natural handheld camera follows the moment",
    CameraMovementType.GIMBAL.value: "A stabilized gimbal camera glides smoothly through the space",
    CameraMovementType.ZOOM_IN.value: "The lens performs a slow optical zoom in",
    CameraMovementType.ZOOM_OUT.value: "The lens performs a slow optical zoom out",
    CameraMovementType.RACK_FOCUS.value: "The lens holds steady while performing a deliberate rack focus",
}

H3GenerationMode = Literal["ref2va", "t2v", "continue_last_video"]


def round_h3_frames(seconds: float, fps: int = 24) -> int:
    """Redondea duracion en segundos a la grilla oficial de MiniMax H3: 17n + 5 (4–15s -> 90..362f)."""
    raw = seconds * fps
    n = max(5, min(21, round((raw - 5) / 17)))
    return n * 17 + 5


def resolve_480p_resolution(aspect_ratio: str) -> str:
    return ASPECT_TO_480P.get(aspect_ratio.strip(), "832x480")


def _find_parent_entity_id(entity_id: str, all_entity_ids: list[str] | set[str]) -> str | None:
    """Detecta si `entity_id` es variante/estado de otra entidad base (ej. CHAR-01-STATE -> CHAR-01)."""
    target_up = entity_id.upper()
    candidates = sorted((eid for eid in all_entity_ids if eid != entity_id), key=len, reverse=True)
    for cand in candidates:
        cand_up = cand.upper()
        if target_up.startswith(f"{cand_up}-") or target_up.startswith(f"{cand_up}_"):
            return cand
    return None


def compile_flux_klein_asset_prompt(
    entity: BibleEntity,
    *,
    visual_tone: str = "",
    era: str = "",
    has_parent_ref: bool = False,
    parent_id: str | None = None,
) -> str:
    """Compila un prompt limpio para generar una ficha de referencia con Flux 3 Klein 5.6B.

    Verificado contra `X:\\Wan2GP\\models\\flux3\\flux3_handler.py`:
    - Cuando se pasan `image_refs`, Flux 3 Klein requiere `video_prompt_type="I"` y referencias `<ref_image_0>`.
    """
    tone_part = f" Visual tone: {visual_tone}." if visual_tone.strip() else ""
    era_part = f" Era: {era}." if era.strip() else ""
    desc = entity.canonical_description.strip()
    if parent_id and parent_id in desc:
        desc = desc.replace(parent_id, "the person in <ref_image_0>")

    # Incluir siempre entity.name para que Flux 3 sepa QUE objeto/lugar/personaje es (no solo su material)
    name_clean = (entity.name or "").strip()
    if name_clean and name_clean.lower() not in desc.lower():
        subject_label = f"{name_clean} ({desc})" if desc else name_clean
    else:
        subject_label = desc or name_clean

    if has_parent_ref:
        return (
            f"Bounded edit of <ref_image_0>: keep the exact same person, face, age, hair, build, "
            f"clothing style, neutral studio grey background, soft lighting, and framing from <ref_image_0> unchanged. "
            f"Apply only this state/variant change to the person in <ref_image_0>: {desc}. "
            f"Photorealistic 35mm film still, sharp focus.{tone_part}{era_part}"
        )

    if entity.kind == "character":
        return (
            f"Cinematic character reference portrait of {subject_label}. "
            f"Neutral studio grey background, soft even key lighting, natural skin texture, "
            f"clear front three-quarter view showing face, hair, clothing, and distinctive accessories, "
            f"photorealistic 35mm film still, sharp focus.{tone_part}{era_part}"
        )

    # Estructuras grandes o vehiculos mal clasificados como prop deben fotografiarse a escala real en entorno, nunca como "product still" de estudio
    large_scale_keywords = (
        "cabina", "peaje", "caseta", "edificio", "casa", "puerta", "barrera", "estacion", "puente",
        "auto", "coche", "camion", "colectivo", "omnibus", "bus", "vehiculo", "moto", "tren",
        "booth", "toll", "building", "house", "gate", "barrier", "truck", "car", "vehicle", "station",
    )
    is_large_structure = any(k in subject_label.lower() for k in large_scale_keywords)

    if entity.kind == "prop" and not is_large_structure:
        return (
            f"Cinematic reference photograph of {subject_label}. "
            f"Clear recognizable object form, realistic material texture and natural scale, "
            f"clean uncluttered background, soft directional lighting, photorealistic 35mm film still, sharp focus.{tone_part}{era_part}"
        )
    return (
        f"Full-scale cinematic establishing reference photograph of {subject_label}. "
        f"Real-world exterior/architectural scale in its natural environment, no people in frame, "
        f"clear recognizable structure, signage, and details, natural daylight, wide 35mm film still, high detail.{tone_part}{era_part}"
    )


def compile_flux_klein_first_frame_prompt(
    shot: Shot,
    bible: ContinuityBible | None,
    *,
    num_refs: int = 0,
) -> str:
    """Compila un prompt de keyframe inicial (first frame) para Flux 3 Klein 5.6B."""
    base = shot.video_prompt.text.strip()
    if bible:
        for ent in sorted(bible.entities, key=lambda e: len(e.id), reverse=True):
            if ent.id in base:
                base = base.replace(f"({ent.id})", "").replace(f"[{ent.id}]", "").replace(ent.id, ent.canonical_description)
        base = " ".join(base.split())
    lighting = shot.lighting_and_color or (bible.time_and_lighting if bible else "")
    light_part = f" Lighting: {lighting}." if (lighting and not _looks_spanish(lighting)) else ""
    comp = (shot.composition or "").strip()
    comp_part = f" Spatial blocking: {comp}." if (comp and not _looks_spanish(comp)) else ""
    ref_part = ""
    if num_refs > 0:
        tags = ", ".join(f"<ref_image_{i}>" for i in range(num_refs))
        ref_part = (
            f" Use {tags} strictly for visual identity, materials, colors, and design; "
            "DO NOT copy the camera angle, pose, or orientation from the reference sheets—re-orient every "
            "subject and vehicle naturally to match this shot's exact perspective, lane/floor alignment, and physical geometry."
        )
    return (
        f"Opening cinematic film still frame ({shot.shot_size.value.replace('_', ' ')}, "
        f"{shot.camera_angle.value.replace('_', ' ')}): {base}{comp_part}{light_part}{ref_part} "
        "Strict physical and directional coherence: grounded contact with the ground, realistic scale, uniform shadow direction, "
        "and all vehicles in the same lane or queue aligned straight and parallel facing the exact same travel direction nose-to-tail "
        "(never diagonal across lanes, never facing opposite directions in the same queue). "
        "Single crisp still frame, 35mm cinema lens, natural film grain, no text or watermarks."
    )


_SPANISH_HINT_RE = re.compile(
    r"[áéíóúñüÁÉÍÓÚÑÜ¿¡]|\b(?:el|la|los|las|del|con|una|unos|unas|para|por|hacia|sobre|desde|mientras|"
    r"entre|sujeto|camara|plano|toma|escena|mostrando|muestra|mantiene|revela|refleja|mirada|rostro|"
    r"hombre|mujer|cabina|peaje|calor|sudor|camisa|ventanilla|desgastada|concreto)\b",
    flags=re.IGNORECASE,
)


def _looks_spanish(text: str) -> bool:
    """Detecta si un campo de direccion interno esta escrito en espanol para no mezclarlo en prompts EN."""
    t = (text or "").strip()
    if not t:
        return False
    return bool(_SPANISH_HINT_RE.search(t))


def _first_english_sentence(text: str, max_chars: int = 160) -> str:
    """Extrae una frase breve en ingles desde `video_prompt.text` para usar como summary limpio."""
    clean = " ".join((text or "").split())
    if not clean:
        return "A cinematic single take with natural motion and stable continuity."
    first = re.split(r"(?<=[.!?])\s+", clean, maxsplit=1)[0]
    if len(first) <= max_chars:
        return first
    return first[: max_chars - 3].rsplit(" ", 1)[0] + "..."


def compile_minimax_h3_prompt(
    shot: Shot,
    bible: ContinuityBible | None,
    *,
    mode: H3GenerationMode = "ref2va",
    has_first_frame: bool = False,
    allow_dialogue: bool = False,
    allow_music: bool = False,
) -> str:
    """Compila el prompt nativo de MiniMax H3 siguiendo las reglas exactas de Wan2GP (`prompt_enhancer.py`).

    Sin lineas en blanco internas (compatible con ventanas deslizantes PW) y sin depender del enhancer Qwen.
    Por defecto (`allow_dialogue=False, allow_music=False`): solo sonido ambiente/foley, sin voces ni musica.
    Cuando el idioma del prompt es ingles (`en`), nunca mezcla campos internos en espanol (biblia/intencion/motivacion).
    """
    emap = bible.entity_map() if bible else {}
    used_entities = [emap[eid] for eid in shot.bible_entity_ids if eid in emap]
    cam_phrase = CAMERA_GLOSSARY_H3.get(shot.camera_movement.type.value, "The camera holds steady")
    dur = int(round(shot.clip_duration_target_seconds))
    target_is_en = (shot.video_prompt.language or "en").lower().startswith("en")

    base_desc = shot.video_prompt.text.strip()
    if bible:
        for ent in sorted(bible.entities, key=lambda e: len(e.id), reverse=True):
            if ent.id in base_desc:
                base_desc = base_desc.replace(f"({ent.id})", "").replace(f"[{ent.id}]", "")
                repl = (
                    f"the {ent.kind}"
                    if (target_is_en and _looks_spanish(ent.canonical_description))
                    else ent.canonical_description
                )
                base_desc = base_desc.replace(ent.id, repl)
        base_desc = " ".join(base_desc.split())

    sound_constraints: list[str] = []
    if not allow_dialogue:
        sound_constraints.append("No spoken dialogue, no voices, no speech.")
    if not allow_music:
        sound_constraints.append("No music, purely natural ambient sound and physical foley only.")
    sound_suffix = (" " + " ".join(sound_constraints)) if sound_constraints else ""
    raw_sound = (shot.soundscape or "").strip()
    if not raw_sound or (target_is_en and _looks_spanish(raw_sound)):
        base_sound = (
            "Subtle natural room ambience, realistic fabric and movement foley, "
            "quiet atmospheric presence matching the environment."
        )
    else:
        base_sound = raw_sound
    if not base_sound.endswith("."):
        base_sound += "."
    soundscape = f"{base_sound}{sound_suffix}"
    music_line = "non_diegetic_music: N/A" if not allow_music else "non_diegetic_music: Subtle atmospheric underscore matching the mood."
    no_dialogue_visual = " No speaking or lip movement; silent visual performance." if not allow_dialogue else ""

    summary_purpose = (
        _first_english_sentence(base_desc)
        if (target_is_en and _looks_spanish(shot.dramatic_purpose))
        else shot.dramatic_purpose
    )

    if mode == "t2v" or (mode == "ref2va" and not used_entities and not has_first_frame):
        # Formato oficial de 4 secciones (verificado en defaults/minimax_h3_singularity_v2.json)
        return "\n".join(
            [
                f"summary: A {dur}-second cinematic single take: {summary_purpose}",
                f"detailed_description: [Shot 1] {base_desc} {cam_phrase}.{no_dialogue_visual}",
                f"overall_soundscape: {soundscape}",
                music_line,
            ]
        )

    # Formato oficial de 6 secciones para Ref2VA / Continue Last Video (verificado en prompt_enhancer.py)
    pic_idx = 1
    subj_lines: list[str] = []
    ret_lines: list[str] = []

    if has_first_frame:
        subj_lines.append(
            f"<Picture {pic_idx}> is the exact opening frame of [Shot 1] at 0.00 seconds, "
            "anchoring composition, lighting, and visual identity."
        )
        ret_lines.append(
            f"<Picture {pic_idx}> (appears in [Shot 1]): fully_preserved - opening frame composition, "
            "subjects, wardrobe, and lighting continue seamlessly from 0.00 seconds."
        )
        pic_idx += 1

    for s_idx, ent in enumerate(used_entities, start=1):
        ret_mode = getattr(ent, "retention_mode", "fully_preserved") or "fully_preserved"
        if target_is_en and (_looks_spanish(ent.canonical_description) or _looks_spanish(ent.name)):
            subj_lines.append(
                f"<Subject {s_idx}> is the referenced {ent.kind} from <Picture {pic_idx}>, "
                "preserving exact visual identity, appearance, wardrobe, and distinctive details."
            )
        else:
            subj_lines.append(
                f"<Subject {s_idx}> is the {ent.kind} ({ent.name}) from <Picture {pic_idx}>: "
                f"{ent.canonical_description}, preserving exact identity, appearance, and details."
            )
        ret_lines.append(
            f"<Subject {s_idx}> (appears in [Shot 1]): {ret_mode} - exact visual identity, "
            "proportions, textures, and distinctive details remain stable throughout the shot."
        )
        pic_idx += 1

    if mode == "continue_last_video":
        task_tag = "[video continuation]"
        summary_line = f"{task_tag} Continue seamlessly from the previous shot for {dur} seconds: {summary_purpose}"
        if not subj_lines:
            subj_lines.append("<Video 1> is the immediately preceding shot providing continuous visual and spatial context.")
            ret_lines.append("<Video 1> (appears in [Shot 1]): partially_preserved - identity, wardrobe, lighting, and geography continue naturally.")
    else:
        task_tag = "[reference generation]"
        summary_line = f"{task_tag} Generate a {dur}-second cinematic shot preserving all referenced assets: {summary_purpose}"

    subj_refs_text = ", ".join(f"<Subject {i}>" for i in range(1, len(used_entities) + 1))
    ref_clause = f" Featuring {subj_refs_text}." if subj_refs_text else ""
    first_clause = " Continue directly from <Picture 1>." if has_first_frame else ""

    cam_mot = (shot.camera_movement.motivation or "").strip()
    cam_full = f"{cam_phrase} ({cam_mot})." if (cam_mot and not (target_is_en and _looks_spanish(cam_mot))) else f"{cam_phrase}."

    subj_mot = (shot.subject_movement or "").strip()
    subj_mot_clause = (
        f" Subject motion: {subj_mot}."
        if (subj_mot and not (target_is_en and _looks_spanish(subj_mot)))
        else ""
    )

    detailed = (
        f"The target video is a {dur}-second cinematic single take at 24fps. "
        f"[Shot 1]{first_clause}{ref_clause} {base_desc} "
        f"{cam_full}{subj_mot_clause}{no_dialogue_visual} Identity, lighting, and physical continuity remain stable."
    )

    return "\n".join(
        [
            "subject_definitions: " + " ".join(subj_lines),
            f"summary: {summary_line}",
            "retention_analysis: " + " ".join(ret_lines),
            f"detailed_description: {detailed}",
            f"overall_soundscape: {soundscape}",
            music_line,
        ]
    )


def validate_minimax_h3_prompt(
    prompt_text: str,
    *,
    allow_dialogue: bool = False,
    allow_music: bool = False,
) -> dict:
    """Validador estricto de sintaxis MiniMax H3 (Prompt Check inspirado en minimax-h3-prompt-composer)."""
    issues: list[dict] = []
    text = (prompt_text or "").strip()
    if not text:
        return {"is_valid": False, "issues": [{"code": "H3_EMPTY", "severity": "error", "message": "Prompt H3 vacio."}]}

    # 1. Sin lineas en blanco internas (rompen ventanas deslizantes PW en WanGP)
    if "\n\n" in text:
        issues.append(
            {
                "code": "H3_BLANK_LINE",
                "severity": "error",
                "message": "Contiene lineas en blanco internas que WanGP interpreta como separador de ventanas.",
            }
        )

    # 2. Secciones obligatorias y orden
    is_ref2va = "subject_definitions:" in text
    required_sections = (
        ["subject_definitions:", "summary:", "retention_analysis:", "detailed_description:", "overall_soundscape:", "non_diegetic_music:"]
        if is_ref2va
        else ["summary:", "detailed_description:", "overall_soundscape:", "non_diegetic_music:"]
    )
    positions: list[int] = []
    for sec in required_sections:
        pos = text.find(sec)
        if pos == -1:
            issues.append(
                {"code": "H3_MISSING_SECTION", "severity": "error", "message": f"Falta la seccion obligatoria `{sec}`."}
            )
        else:
            positions.append(pos)
    if len(positions) == len(required_sections) and positions != sorted(positions):
        issues.append(
            {"code": "H3_SECTION_ORDER", "severity": "error", "message": "Las secciones de MiniMax H3 no estan en el orden oficial."}
        )

    # 3. [Shot 1] presente
    if "[Shot 1]" not in text:
        issues.append({"code": "H3_MISSING_SHOT1", "severity": "error", "message": "Falta marcador `[Shot 1]` en detailed_description."})

    # 4. Consistencia de <Subject N> entre subject_definitions, retention_analysis y detailed_description
    if is_ref2va and all(s in text for s in ("subject_definitions:", "retention_analysis:", "detailed_description:")):
        s_def = text.split("subject_definitions:", 1)[1].split("summary:", 1)[0]
        s_ret = text.split("retention_analysis:", 1)[1].split("detailed_description:", 1)[0]
        s_det = text.split("detailed_description:", 1)[1].split("overall_soundscape:", 1)[0]
        defined_subjects = sorted(set(re.findall(r"<Subject \d+>", s_def)))
        for subj in defined_subjects:
            if subj not in s_ret:
                issues.append(
                    {"code": "H3_SUBJECT_NOT_IN_RETENTION", "severity": "error", "message": f"{subj} falta en retention_analysis."}
                )
            if subj not in s_det:
                issues.append(
                    {"code": "H3_SUBJECT_NOT_IN_DETAIL", "severity": "warning", "message": f"{subj} no se menciona en detailed_description."}
                )

    # 5. Numeracion contigua de <Picture N> (1..K sin saltos)
    pic_nums = sorted({int(n) for n in re.findall(r"<Picture (\d+)>", text)})
    if pic_nums and pic_nums != list(range(1, len(pic_nums) + 1)):
        issues.append(
            {
                "code": "H3_PICTURE_GAPS",
                "severity": "error",
                "message": f"Numeracion de <Picture N> no contigua desde 1: {pic_nums}.",
            }
        )

    # 6. Reglas de audio (sin dialogos / sin musica)
    if not allow_dialogue and re.search(r"<d>.*?</d>", text, flags=re.IGNORECASE | re.DOTALL):
        issues.append(
            {"code": "H3_DIALOGUE_TAG_FORBIDDEN", "severity": "error", "message": "Contiene tag de dialogo `<d>...</d>` con 'Sin dialogos' activo."}
        )
    if not allow_music and "non_diegetic_music: N/A" not in text:
        issues.append(
            {"code": "H3_MUSIC_NOT_NA", "severity": "warning", "message": "`non_diegetic_music` debe ser `N/A` con 'Sin musica' activo."}
        )

    has_error = any(i["severity"] == "error" for i in issues)
    return {"is_valid": not has_error, "issues": issues}


def build_wan2gp_queue(
    project: ProjectRecord,
    bibles: list[ContinuityBible],
    beats: list[BeatOutput],
    *,
    mode: H3GenerationMode = "ref2va",
    resolution: str | None = None,
    include_asset_jobs: bool = True,
    include_first_frame_jobs: bool = False,
    model_type: str = MINIMAX_H3_DEFAULT_MODEL_TYPE,
    flux_model_type: str = FLUX_KLEIN_DEFAULT_MODEL_TYPE,
    continue_subsequent_shots: bool = False,
    allow_dialogue: bool | None = None,
    allow_music: bool | None = None,
    skip_shot_ids: set[str] | None = None,
    force_new_seed: bool = False,
) -> list[dict]:
    """Construye una cola JSON nativa de Wan2GP (lista de tareas `{id, params}`).

    - `prompt_enhancer` se deja en `""` en todas las tareas para no disparar Qwen en Wan2GP.
    - Por defecto: 480p (`832x480`), `minimax_h3_singularity_v2` + `Lightx2v Ref2V Fusion 8 Steps v1.0`.
    - Audio por defecto (configurable): sin dialogos y sin musica, solo sonido ambiente.
    """
    prefs = project.preferences()
    eff_allow_dialogue = prefs.allow_dialogue if allow_dialogue is None else allow_dialogue
    eff_allow_music = prefs.allow_music if allow_music is None else allow_music
    video_res = resolution or resolve_480p_resolution(project.aspect_ratio)
    bible_by_scene = {b.scene_id: b for b in bibles}
    tasks: list[dict] = []
    task_id = 1
    asset_paths: dict[str, str] = {}

    # Pre-poblar asset_paths con referencias visuales ya vinculadas en la biblia (Fase 6)
    for bible in bibles:
        for ref in bible.visual_references:
            if ref.entity_id and ref.path:
                asset_paths[ref.entity_id] = ref.path

    # 1. Fichas de assets / referencias con Flux 3 Klein 5.6B (16 steps, sin CFG)
    if include_asset_jobs:
        seen_eids: set[str] = set()
        for bible in bibles:
            for ent in bible.entities:
                if ent.id in seen_eids or ent.id in asset_paths:
                    continue
                seen_eids.add(ent.id)
                out_name = f"{project.project_id}_asset_{ent.id}"
                asset_paths[ent.id] = f"outputs/{out_name}.png"
                tasks.append(
                    {
                        "id": task_id,
                        "params": {
                            "model_type": flux_model_type,
                            "base_model_type": flux_model_type,
                            "settings_version": WAN2GP_SETTINGS_VERSION,
                            "prompt": compile_flux_klein_asset_prompt(
                                ent, visual_tone=project.visual_tone, era=project.era
                            ),
                            "resolution": "1024x1024",
                            "image_mode": 1,
                            "batch_size": 1,
                            "num_inference_steps": FLUX_KLEIN_DEFAULT_STEPS,
                            "guidance_scale": 1,
                            "seed": -1,
                            "prompt_enhancer": "",
                            "multi_prompts_gen_type": "FG",
                            "output_filename": out_name,
                        },
                    }
                )
                task_id += 1

    # 2. First frames opcionales con Flux 3 Klein 5.6B + Tomas de video con MiniMax H3 Singularity V2
    first_frame_paths: dict[str, str] = {}
    shot_index_global = 0

    for beat in beats:
        bible = bible_by_scene.get(beat.scene_id)
        for shot in beat.shots:
            if shot.status == ShotStatus.REJECTED:
                continue
            if skip_shot_ids and shot.shot_id in skip_shot_ids:
                continue
            shot_index_global += 1

            shot_mode: H3GenerationMode = mode
            if shot.generation_mode == "continue_last_video":
                shot_mode = "continue_last_video"
            elif continue_subsequent_shots and shot_index_global > 1:
                shot_mode = "continue_last_video"

            # Referencias de imagen vinculadas (Fase 6 reales o planificadas con Flux 3 Klein)
            image_refs = [a.path for a in shot.reference_assets if a.path]
            if not image_refs:
                image_refs = [
                    asset_paths[eid]
                    for eid in shot.bible_entity_ids
                    if eid in asset_paths
                ]

            has_ff = (include_first_frame_jobs and shot_mode != "continue_last_video" and not shot.first_frame)
            if has_ff:
                ff_name = f"{project.project_id}_{shot.shot_id}_firstframe"
                first_frame_paths[shot.shot_id] = f"outputs/{ff_name}.png"
                ff_params: dict = {
                    "model_type": flux_model_type,
                    "base_model_type": flux_model_type,
                    "settings_version": WAN2GP_SETTINGS_VERSION,
                    "prompt": compile_flux_klein_first_frame_prompt(shot, bible, num_refs=len(image_refs)),
                    "resolution": video_res,
                    "image_mode": 1,
                    "batch_size": 1,
                    "num_inference_steps": FLUX_KLEIN_DEFAULT_STEPS,
                    "guidance_scale": 1,
                    "seed": shot.seed_hint if shot.seed_hint is not None else -1,
                    "prompt_enhancer": "",
                    "video_prompt_type": "I" if image_refs else "",
                    "multi_prompts_gen_type": "FG",
                    "output_filename": ff_name,
                }
                if image_refs:
                    ff_params["image_refs"] = image_refs
                tasks.append({"id": task_id, "params": ff_params})
                task_id += 1

            effective_first_frame = first_frame_paths.get(shot.shot_id) or shot.first_frame
            has_any_first_frame = bool(effective_first_frame)

            # Flags verificados contra Wan2GP queue.json y shared/api.py:
            # - image_prompt_type: "L" = continuar ultimo video, "S" = start frame, "E" = end frame
            # - video_prompt_type: "I" = usar image_refs de identidad/locacion
            if shot_mode == "continue_last_video":
                image_prompt_type = "L"
            else:
                image_prompt_type = ""
                if has_any_first_frame:
                    image_prompt_type += "S"
                if shot.last_frame:
                    image_prompt_type += "E"
            video_prompt_type = "I" if image_refs else ""

            model_spec = MINIMAX_H3_MODEL_SPECS.get(
                model_type,
                {
                    "base_model_type": "minimax_h3_ref2va_pruned" if "pruned" in model_type else MINIMAX_H3_BASE_MODEL_TYPE,
                    "use_fusion_lora": "pdd" not in model_type and "hyperflow" not in model_type,
                    "sliding_window_size": 362 if "pruned" in model_type else 192,
                },
            )
            activated_loras = [MINIMAX_H3_FUSION_8STEP_LORA] if model_spec["use_fusion_lora"] else []
            loras_mult = "1.0" if model_spec["use_fusion_lora"] else ""

            params: dict = {
                "model_type": model_type,
                "base_model_type": model_spec["base_model_type"],
                "settings_version": WAN2GP_SETTINGS_VERSION,
                "image_mode": 0,
                "prompt": compile_minimax_h3_prompt(
                    shot,
                    bible,
                    mode=shot_mode,
                    has_first_frame=has_any_first_frame,
                    allow_dialogue=eff_allow_dialogue,
                    allow_music=eff_allow_music,
                ),
                "resolution": video_res,
                "video_length": round_h3_frames(shot.clip_duration_target_seconds, fps=24),
                "seed": -1 if force_new_seed else (shot.seed_hint if shot.seed_hint is not None else -1),
                "force_fps": "",
                "num_inference_steps": 8,
                "guidance_scale": 1,
                "guidance_phases": 1,
                "flow_shift": 12,
                "sample_solver": "euler",
                "activated_loras": activated_loras,
                "loras_multipliers": loras_mult,
                "image_prompt_type": image_prompt_type,
                "video_prompt_type": video_prompt_type,
                "audio_prompt_type": "",
                "prompt_enhancer": "",
                "remove_background_images_ref": 0,
                "sliding_window_size": model_spec["sliding_window_size"],
                "sliding_window_overlap": 18,
                "overrides": "",
                "custom_settings": {
                    "h3_mask_mode": "grouped_rows",
                    "audio_refinement": "none",
                    "h3_reference_compression": "off",
                },
                "output_filename": f"{project.project_id}_{shot.shot_id}",
            }
            if has_ff:
                params["image_start"] = first_frame_paths[shot.shot_id]
            elif shot.first_frame:
                params["image_start"] = shot.first_frame
            if shot.last_frame:
                params["image_end"] = shot.last_frame
            if image_refs:
                params["image_refs"] = image_refs

            tasks.append({"id": task_id, "params": params})
            task_id += 1

    return tasks


def build_flux3_asset_tasks(
    project: ProjectRecord,
    bibles: list[ContinuityBible],
    *,
    entity_id: str | None = None,
    seed: int | None = None,
    flux_model_type: str = FLUX_KLEIN_DEFAULT_MODEL_TYPE,
) -> list[dict]:
    """Construye tareas de Flux 3 Klein 5.6B para todas las fichas pendientes o UNA entidad especifica (regenerar).

    Si una entidad es variante/estado de una entidad base (ej. `CHAR-01-STATE` -> `CHAR-01`) y la entidad base
    ya tiene referencia visual, se pasa automaticamente como `image_refs` para preservar la identidad facial/fisica.
    """
    existing_ref_paths: dict[str, str] = {}
    all_entity_ids: list[str] = []
    for bible in bibles:
        for ent in bible.entities:
            if ent.id not in all_entity_ids:
                all_entity_ids.append(ent.id)
        for ref in bible.visual_references:
            if ref.entity_id and ref.path:
                existing_ref_paths[ref.entity_id] = ref.path

    # Ordenar entidades base antes que sus variantes (ej. CHAR-01 antes que CHAR-01-STATE)
    ordered_entities: list[BibleEntity] = []
    seen_eids: set[str] = set()
    for bible in bibles:
        for ent in bible.entities:
            if ent.id in seen_eids:
                continue
            seen_eids.add(ent.id)
            ordered_entities.append(ent)
    ordered_entities.sort(key=lambda e: (1 if _find_parent_entity_id(e.id, all_entity_ids) else 0, e.id))

    tasks: list[dict] = []
    task_id = 1
    for ent in ordered_entities:
        if entity_id is not None:
            if ent.id != entity_id:
                continue
        elif ent.id in existing_ref_paths:
            continue

        parent_id = _find_parent_entity_id(ent.id, all_entity_ids)
        parent_ref_path = existing_ref_paths.get(parent_id) if parent_id else None
        out_name = f"{project.project_id}_asset_{ent.id}"
        params: dict = {
            "model_type": flux_model_type,
            "base_model_type": flux_model_type,
            "settings_version": WAN2GP_SETTINGS_VERSION,
            "prompt": compile_flux_klein_asset_prompt(
                ent,
                visual_tone=project.visual_tone,
                era=project.era,
                has_parent_ref=bool(parent_ref_path),
                parent_id=parent_id,
            ),
            "resolution": "1024x1024",
            "image_mode": 1,
            "batch_size": 1,
            "num_inference_steps": FLUX_KLEIN_DEFAULT_STEPS,
            "guidance_scale": 1,
            "seed": seed if seed is not None else -1,
            "prompt_enhancer": "",
            "video_prompt_type": "I" if parent_ref_path else "",
            "multi_prompts_gen_type": "FG",
            "output_filename": out_name,
        }
        if parent_ref_path:
            params["image_refs"] = [parent_ref_path]
        tasks.append({"id": task_id, "params": params})
        task_id += 1
    return tasks


def build_flux3_first_frame_tasks(
    project: ProjectRecord,
    bibles: list[ContinuityBible],
    beats: list[BeatOutput],
    *,
    shot_id: str | None = None,
    only_unapproved: bool = False,
    seed: int | None = None,
    resolution: str | None = None,
    flux_model_type: str = FLUX_KLEIN_DEFAULT_MODEL_TYPE,
) -> list[dict]:
    """Construye tareas de Flux 3 Klein 5.6B para tomas `new_shot` pendientes, no aprobadas o UNA toma especifica."""
    video_res = resolution or resolve_480p_resolution(project.aspect_ratio)
    bible_by_scene = {b.scene_id: b for b in bibles}
    asset_paths: dict[str, str] = {}
    for bible in bibles:
        for ref in bible.visual_references:
            if ref.entity_id and ref.path:
                asset_paths[ref.entity_id] = ref.path

    tasks: list[dict] = []
    task_id = 1
    for beat in beats:
        bible = bible_by_scene.get(beat.scene_id)
        for shot in beat.shots:
            if shot.status == ShotStatus.REJECTED:
                continue
            if shot_id is not None:
                if shot.shot_id != shot_id:
                    continue
            elif only_unapproved:
                if shot.generation_mode == "continue_last_video" or shot.first_frame_status == "approved":
                    continue
            else:
                if shot.generation_mode == "continue_last_video" or shot.first_frame:
                    continue

            image_refs = [a.path for a in shot.reference_assets if a.path]
            if not image_refs:
                image_refs = [asset_paths[eid] for eid in shot.bible_entity_ids if eid in asset_paths]

            ff_name = f"{project.project_id}_{shot.shot_id}_firstframe"
            if seed is not None:
                resolved_seed = seed
            elif shot_id is not None or only_unapproved:
                resolved_seed = -1
            else:
                resolved_seed = shot.seed_hint if shot.seed_hint is not None else -1
            ff_params: dict = {
                "model_type": flux_model_type,
                "base_model_type": flux_model_type,
                "settings_version": WAN2GP_SETTINGS_VERSION,
                "prompt": compile_flux_klein_first_frame_prompt(shot, bible, num_refs=len(image_refs)),
                "resolution": video_res,
                "image_mode": 1,
                "batch_size": 1,
                "num_inference_steps": FLUX_KLEIN_DEFAULT_STEPS,
                "guidance_scale": 1,
                "seed": resolved_seed,
                "prompt_enhancer": "",
                "video_prompt_type": "I" if image_refs else "",
                "multi_prompts_gen_type": "FG",
                "output_filename": ff_name,
            }
            if image_refs:
                ff_params["image_refs"] = image_refs
            tasks.append({"id": task_id, "params": ff_params})
            task_id += 1

    return tasks


def export_wan2gp_queue_json(
    project: ProjectRecord,
    bibles: list[ContinuityBible],
    beats: list[BeatOutput],
    **kwargs,
) -> str:
    queue = build_wan2gp_queue(project, bibles, beats, **kwargs)
    return json.dumps(queue, ensure_ascii=False, indent=2)
