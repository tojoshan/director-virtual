"""Esquemas de datos versionados (schema_version 1.0) para Director Virtual.

Incluye campos nucleo, campos opcionales, campos reservados para fases futuras
(reference_assets, first_frame, last_frame, seed_hint) y contratos intermedios
del pipeline por etapas (PRD v0.3 secciones 7, 8, 11 y 12).
"""

from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field


class DirectionStyle(str, Enum):
    CLASICO = "clasico"
    CONTEMPLATIVO = "contemplativo"
    DINAMICO = "dinamico"
    SUBJETIVO = "subjetivo"


class DirectorPreferences(BaseModel):
    """Preferencias explicitas del usuario (PRD v0.3 seccion 9). Nunca se infieren automaticamente."""

    pacing: Literal["lento", "medio", "dinamico"] = "medio"
    camera_style: Literal["contenido", "equilibrado", "expresivo"] = "equilibrado"
    detail_shots: Literal["minimos", "narrativos", "frecuentes"] = "narrativos"
    allow_dialogue: bool = False  # Por defecto: sin dialogos (ideal videoclip musical)
    allow_music: bool = False  # Por defecto: sin musica, solo sonido ambiente
    custom_notes: str = ""

    def to_prompt_block(self) -> str:
        lines = [
            f"- Ritmo preferido: {self.pacing}",
            f"- Movimientos de camara: {self.camera_style}",
            f"- Planos detalle / insertos: {self.detail_shots}",
        ]
        if not self.allow_dialogue:
            lines.append("- Audio/dialogo: NO incluir dialogos hablados ni lip-sync; narracion puramente visual.")
        if not self.allow_music:
            lines.append("- Musica: NO incluir musica ni banda sonora; unicamente sonido ambiente/foley natural.")
        if self.custom_notes.strip():
            lines.append(f"- Notas explicitas del usuario: {self.custom_notes.strip()}")
        return "\n".join(lines)


class ShotStatus(str, Enum):
    PROPOSED = "proposed"
    APPROVED = "approved"
    LOCKED = "locked"
    STALE = "stale"
    REJECTED = "rejected"


class ShotSize(str, Enum):
    EXTREME_WIDE = "extreme_wide"
    WIDE = "wide"
    FULL = "full"
    MEDIUM = "medium"
    MEDIUM_CLOSE_UP = "medium_close_up"
    CLOSE_UP = "close_up"
    EXTREME_CLOSE_UP = "extreme_close_up"
    DETAIL = "detail"
    INSERT = "insert"


class CameraAngle(str, Enum):
    EYE_LEVEL = "eye_level"
    HIGH_ANGLE = "high_angle"
    LOW_ANGLE = "low_angle"
    OVERHEAD = "overhead"
    WORMS_EYE = "worms_eye"
    PROFILE = "profile"
    THREE_QUARTER = "three_quarter"
    DUTCH = "dutch"
    POV = "pov"
    OVER_THE_SHOULDER = "over_the_shoulder"


class CameraMovementType(str, Enum):
    STATIC = "static"
    PAN = "pan"
    SLOW_PAN = "slow_pan"
    TILT = "tilt"
    TRACKING = "tracking"
    DOLLY_IN = "dolly_in"
    DOLLY_OUT = "dolly_out"
    CRANE = "crane"
    HANDHELD = "handheld"
    GIMBAL = "gimbal"
    ZOOM_IN = "zoom_in"
    ZOOM_OUT = "zoom_out"
    RACK_FOCUS = "rack_focus"


class TransitionType(str, Enum):
    CUT = "cut"
    DISSOLVE = "dissolve"
    FADE_IN = "fade_in"
    FADE_OUT = "fade_out"
    MATCH_CUT = "match_cut"
    SOUND_BRIDGE = "sound_bridge"


class SourceSpan(BaseModel):
    start: int = Field(..., ge=0, description="Indice inicial (caracteres) en el texto fuente.")
    end: int = Field(..., ge=0, description="Indice final (exclusivo) en el texto fuente.")


class CameraMovement(BaseModel):
    type: CameraMovementType
    motivation: str = Field(..., min_length=1, description="Razon narrativa del movimiento o estatismo.")


class InventedElement(BaseModel):
    item: str = Field(..., min_length=1)
    reason: str = Field(default="", description="Justificacion narrativa de la inferencia.")
    approved: bool = Field(default=False)


class VideoPrompt(BaseModel):
    text: str = Field(..., min_length=1)
    language: str = Field(default="en", description="Idioma del prompt compilado.")
    target_model: str = Field(default="minimax_h3", description="Perfil de modelo de video objetivo.")


class ReferenceAsset(BaseModel):
    """Reservado para Fase 6 (referencias visuales)."""

    asset_id: str
    entity_id: str | None = None
    kind: Literal["character", "location", "prop", "style"] = "character"
    path: str


class BibleEntity(BaseModel):
    id: str = Field(..., min_length=2, description="ID estable, p. ej. CHAR-astronauta, LOC-habitacion, PROP-casco.")
    kind: Literal["character", "location", "prop"]
    name: str = Field(..., min_length=1)
    canonical_description: str = Field(
        ...,
        min_length=3,
        description="Descripcion canonica corta que se reutiliza literalmente en cada prompt.",
    )
    retention_mode: Literal["fully_preserved", "partially_preserved", "attribute_transfer", "weak_reference"] = Field(
        default="fully_preserved",
        description="Modo de retencion visual para MiniMax H3 Ref2VA.",
    )
    notes: str = Field(default="")


class ContinuityBible(BaseModel):
    id: str = Field(..., min_length=1)
    scene_id: str = Field(..., min_length=1)
    version: int = Field(default=1, ge=1)
    entities: list[BibleEntity] = Field(default_factory=list)
    time_and_lighting: str = Field(default="")
    blocking: str = Field(default="")
    cinematic_continuity: str = Field(
        default="",
        description="Eje de accion, direccion de mirada, lado de pantalla, raccord.",
    )
    # Reservado para Fase 6
    visual_references: list[ReferenceAsset] = Field(default_factory=list)

    def entity_ids(self) -> set[str]:
        return {e.id for e in self.entities}

    def entity_map(self) -> dict[str, BibleEntity]:
        return {e.id: e for e in self.entities}


class ContinuityBibleRef(BaseModel):
    id: str
    version: int = Field(..., ge=1)


class Shot(BaseModel):
    # Campos nucleo (Seccion 7.1)
    shot_id: str = Field(..., min_length=1)
    scene_id: str = Field(..., min_length=1)
    beat_id: str = Field(..., min_length=1)
    source_span: SourceSpan | None = None
    is_invented_shot: bool = Field(
        default=False,
        description="True solo si la toma es un inserto o plano propuesto no literal en el texto.",
    )
    order: int = Field(..., ge=1)
    dramatic_purpose: str = Field(..., min_length=1)
    visual_description: str = Field(..., min_length=1)
    subject_action: str = Field(..., min_length=1)
    shot_size: ShotSize
    camera_angle: CameraAngle
    camera_movement: CameraMovement
    subject_movement: str = Field(..., min_length=1)
    estimated_duration_seconds: float = Field(..., gt=0)
    clip_duration_target_seconds: float = Field(..., gt=0)
    transition: TransitionType = TransitionType.CUT
    video_prompt: VideoPrompt
    status: ShotStatus = ShotStatus.PROPOSED
    version: int = Field(default=1, ge=1)

    # Referencia a entidad(es) de la biblia usadas en la toma
    bible_entity_ids: list[str] = Field(default_factory=list)
    bible_version_compiled: int = Field(default=1, ge=1)

    # Campos opcionales (Seccion 7.2)
    lens_and_focus: str | None = None
    composition: str | None = None
    lighting_and_color: str | None = None
    soundscape: str | None = Field(
        default=None,
        description="Sonido ambiente / foley fisico concreto de esta toma (sin dialogos ni musica por defecto).",
    )
    continuity_notes: str | None = None
    negative_prompt: str | None = None
    invented_elements: list[InventedElement] = Field(default_factory=list)
    alternatives: list[str] = Field(default_factory=list)

    # Campos reservados / Fase 6 (referencias visuales y continuidad entre clips)
    generation_mode: Literal["new_shot", "continue_last_video"] = Field(
        default="new_shot",
        description="new_shot (toma nueva con first_frame + Ref2VA) o continue_last_video (continuar clip anterior).",
    )
    reference_assets: list[ReferenceAsset] = Field(default_factory=list)
    first_frame: str | None = None
    first_frame_status: Literal["pending", "approved", "rejected"] = "pending"
    video_status: Literal["pending", "approved", "rejected"] = "pending"
    last_frame: str | None = None
    seed_hint: int | None = None


class BeatOutput(BaseModel):
    """Contrato de salida JSON principal por beat (Seccion 12)."""

    schema_version: str = Field(default="1.0")
    project_id: str
    scene_id: str
    beat_id: str
    source_span: SourceSpan
    source_text: str
    dramatic_intent: str
    continuity_bible_ref: ContinuityBibleRef
    shots: list[Shot] = Field(default_factory=list)
    open_assumptions: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Esquemas intermedios para el pipeline por etapas (Seccion 11.1)
# ---------------------------------------------------------------------------


class Stage1BeatDraft(BaseModel):
    beat_id: str
    summary: str
    excerpt: str = Field(..., min_length=1, description="Fragmento literal del texto original.")
    location_hint: str = ""
    time_hint: str = ""
    characters: list[str] = Field(default_factory=list)


class Stage1SceneDraft(BaseModel):
    scene_id: str
    title: str
    location: str
    time_of_day: str
    beats: list[Stage1BeatDraft] = Field(..., min_length=1)


class Stage1SegmentationResult(BaseModel):
    scenes: list[Stage1SceneDraft] = Field(..., min_length=1)
    open_assumptions: list[str] = Field(default_factory=list)


class Stage2AnalysisResult(BaseModel):
    dramatic_intent: str = Field(..., min_length=1)
    emotional_arc: str = Field(..., min_length=1)
    required_visual_information: list[str] = Field(..., min_length=1)
    entities: list[BibleEntity] = Field(default_factory=list)
    time_and_lighting: str = Field(default="")
    blocking: str = Field(default="")
    cinematic_continuity: str = Field(default="")
    constraints: list[str] = Field(default_factory=list)
    open_assumptions: list[str] = Field(default_factory=list)


class Stage3ShotPlanItem(BaseModel):
    order: int = Field(..., ge=1)
    dramatic_purpose: str = Field(..., min_length=1)
    shot_size: ShotSize
    camera_angle: CameraAngle
    estimated_duration_seconds: float = Field(..., gt=0)
    transition: TransitionType = TransitionType.CUT
    is_invented_shot: bool = False
    bible_entity_ids: list[str] = Field(default_factory=list)


class Stage3CoveragePlanResult(BaseModel):
    rhythm_justification: str = Field(..., min_length=1)
    shots: list[Stage3ShotPlanItem] = Field(..., min_length=1)


class Stage4ShotDetailResult(BaseModel):
    visual_description: str = Field(..., min_length=1)
    subject_action: str = Field(..., min_length=1)
    camera_movement: CameraMovement
    subject_movement: str = Field(..., min_length=1)
    lens_and_focus: str | None = None
    composition: str | None = None
    lighting_and_color: str | None = None
    soundscape: str | None = None
    continuity_notes: str | None = None
    invented_elements: list[InventedElement] = Field(default_factory=list)


class Stage6CompiledPromptResult(BaseModel):
    text: str = Field(..., min_length=1)
    language: str = Field(default="en")
