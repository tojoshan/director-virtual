"""Validaciones deterministas en codigo (PRD v0.3 seccion 11.2 y criterios AC-05, AC-11, AC-12)."""

from __future__ import annotations

from dataclasses import dataclass, field

from director_virtual.schemas import BeatOutput, ContinuityBible, Shot


@dataclass
class ValidationIssue:
    code: str
    severity: str  # "error" | "warning"
    message: str
    shot_id: str | None = None


@dataclass
class ValidationReport:
    issues: list[ValidationIssue] = field(default_factory=list)

    @property
    def is_valid(self) -> bool:
        return not any(i.severity == "error" for i in self.issues)

    @property
    def errors(self) -> list[ValidationIssue]:
        return [i for i in self.issues if i.severity == "error"]

    @property
    def warnings(self) -> list[ValidationIssue]:
        return [i for i in self.issues if i.severity == "warning"]


_CAMERA_WORDS = {
    "pan",
    "paneo",
    "tilt",
    "dolly",
    "travelling",
    "tracking",
    "crane",
    "grua",
    "zoom",
    "handheld",
    "gimbal",
    "rack focus",
}


def validate_beat_output(
    beat: BeatOutput,
    bible: ContinuityBible,
    *,
    clip_duration_min: float = 4.0,
    clip_duration_limit: float = 14.0,
    target_total_duration: float | None = None,
) -> ValidationReport:
    """Valida reglas deterministas sobre una secuencia de tomas."""
    report = ValidationReport()
    known_entities = bible.entity_ids()

    if not beat.shots:
        report.issues.append(
            ValidationIssue(
                code="NO_SHOTS",
                severity="error",
                message="La secuencia no contiene ninguna toma.",
            )
        )
        return report

    seen_orders: set[int] = set()
    seen_shot_ids: set[str] = set()
    total_duration = 0.0

    for shot in beat.shots:
        total_duration += shot.clip_duration_target_seconds

        # 1. IDs unicos
        if shot.shot_id in seen_shot_ids:
            report.issues.append(
                ValidationIssue(
                    code="DUPLICATE_SHOT_ID",
                    severity="error",
                    message=f"shot_id duplicado: {shot.shot_id}",
                    shot_id=shot.shot_id,
                )
            )
        seen_shot_ids.add(shot.shot_id)

        # 2. Ordenes unicos
        if shot.order in seen_orders:
            report.issues.append(
                ValidationIssue(
                    code="DUPLICATE_ORDER",
                    severity="error",
                    message=f"Orden duplicado ({shot.order}) en la secuencia.",
                    shot_id=shot.shot_id,
                )
            )
        seen_orders.add(shot.order)

        # 3. Limites de duracion de clip (AC-11 + minimo real de MiniMax H3)
        if shot.clip_duration_target_seconds > clip_duration_limit:
            report.issues.append(
                ValidationIssue(
                    code="CLIP_DURATION_EXCEEDED",
                    severity="error",
                    message=(
                        f"clip_duration_target_seconds ({shot.clip_duration_target_seconds}s) "
                        f"supera el limite configurado ({clip_duration_limit}s)."
                    ),
                    shot_id=shot.shot_id,
                )
            )
        if shot.clip_duration_target_seconds < clip_duration_min:
            report.issues.append(
                ValidationIssue(
                    code="CLIP_DURATION_BELOW_MIN",
                    severity="warning",
                    message=(
                        f"clip_duration_target_seconds ({shot.clip_duration_target_seconds}s) "
                        f"es menor que el minimo recomendado del modelo ({clip_duration_min}s)."
                    ),
                    shot_id=shot.shot_id,
                )
            )

        # 4. Trazabilidad al texto fuente salvo toma marcada como inventada (AC-12)
        if shot.source_span is None and not shot.is_invented_shot:
            report.issues.append(
                ValidationIssue(
                    code="MISSING_SOURCE_SPAN",
                    severity="error",
                    message="La toma no tiene source_span y no esta marcada como is_invented_shot.",
                    shot_id=shot.shot_id,
                )
            )
        elif shot.source_span is not None and shot.source_span.end < shot.source_span.start:
            report.issues.append(
                ValidationIssue(
                    code="INVALID_SOURCE_SPAN",
                    severity="error",
                    message=f"source_span invalido: {shot.source_span.start}..{shot.source_span.end}",
                    shot_id=shot.shot_id,
                )
            )

        # 5. IDs de biblia existentes
        for eid in shot.bible_entity_ids:
            if eid not in known_entities:
                report.issues.append(
                    ValidationIssue(
                        code="UNKNOWN_BIBLE_ENTITY",
                        severity="error",
                        message=f"Referencia a entidad inexistente en la biblia: {eid}",
                        shot_id=shot.shot_id,
                    )
                )

        # 6. camera_movement distinto de subject_movement (AC-05)
        cam_norm = shot.camera_movement.type.value.strip().lower()
        cam_mot = shot.camera_movement.motivation.strip().lower()
        subj_norm = shot.subject_movement.strip().lower()
        if subj_norm == cam_norm or (subj_norm and subj_norm == cam_mot):
            report.issues.append(
                ValidationIssue(
                    code="CAMERA_SUBJECT_MOVEMENT_CONFLATED",
                    severity="error",
                    message="subject_movement repite camera_movement en lugar de describir el movimiento del sujeto.",
                    shot_id=shot.shot_id,
                )
            )
        if any(w in subj_norm.split() for w in _CAMERA_WORDS):
            report.issues.append(
                ValidationIssue(
                    code="CAMERA_TERM_IN_SUBJECT_MOVEMENT",
                    severity="warning",
                    message=f"subject_movement parece contener terminologia de camara: '{shot.subject_movement}'.",
                    shot_id=shot.shot_id,
                )
            )

        # 7. Prompt no vacio y sin fuga de IDs internos de biblia
        if not shot.video_prompt.text.strip():
            report.issues.append(
                ValidationIssue(
                    code="EMPTY_VIDEO_PROMPT",
                    severity="error",
                    message="video_prompt.text esta vacio.",
                    shot_id=shot.shot_id,
                )
            )
        else:
            for eid in known_entities:
                if eid in shot.video_prompt.text:
                    report.issues.append(
                        ValidationIssue(
                            code="LEAKED_BIBLE_ID",
                            severity="warning",
                            message=f"video_prompt contiene el ID interno '{eid}' en lugar de solo su descripcion canonica.",
                            shot_id=shot.shot_id,
                        )
                    )

    # 8. Ordenes contiguos 1..N (warning si hay huecos)
    expected_orders = set(range(1, len(beat.shots) + 1))
    if seen_orders != expected_orders:
        report.issues.append(
            ValidationIssue(
                code="NON_CONTIGUOUS_ORDER",
                severity="warning",
                message=f"Los ordenes {sorted(seen_orders)} no son contiguos 1..{len(beat.shots)}.",
            )
        )

    # 9. Duracion total frente a objetivo (warning, no bloqueante segun seccion 5)
    if target_total_duration is not None and total_duration > target_total_duration:
        report.issues.append(
            ValidationIssue(
                code="TARGET_DURATION_EXCEEDED",
                severity="warning",
                message=(
                    f"La duracion total ({total_duration:.1f}s) excede la duracion objetivo "
                    f"({target_total_duration:.1f}s)."
                ),
            )
        )

    # 10. Chequeos de raccord y continuidad avanzada (Fase 3 - Seccion 8)
    _check_raccord(beat, bible, report)

    return report


def _check_raccord(beat: BeatOutput, bible: ContinuityBible, report: ValidationReport) -> None:
    """Chequeos deterministas de raccord entre tomas consecutivas y vigencia de biblia."""
    characters = [e for e in bible.entities if e.kind == "character"]
    if len(characters) >= 2 and not bible.cinematic_continuity.strip():
        report.issues.append(
            ValidationIssue(
                code="RACCORD_MISSING_AXIS",
                severity="warning",
                message=(
                    "Hay 2 o mas personajes en la biblia pero `cinematic_continuity` esta vacio "
                    "(conviene definir eje de accion, lado de pantalla y direccion de mirada)."
                ),
            )
        )

    ordered = sorted(beat.shots, key=lambda s: s.order)
    for idx, shot in enumerate(ordered):
        if shot.bible_version_compiled < bible.version:
            report.issues.append(
                ValidationIssue(
                    code="BIBLE_VERSION_OUTDATED",
                    severity="warning",
                    message=(
                        f"Compilada con biblia v{shot.bible_version_compiled}, pero la biblia vigente es v{bible.version}."
                    ),
                    shot_id=shot.shot_id,
                )
            )

        if idx > 0:
            prev = ordered[idx - 1]
            same_entities = set(prev.bible_entity_ids) == set(shot.bible_entity_ids) and bool(shot.bible_entity_ids)
            if (
                prev.shot_size == shot.shot_size
                and prev.camera_angle == shot.camera_angle
                and same_entities
                and prev.transition.value == "cut"
            ):
                report.issues.append(
                    ValidationIssue(
                        code="RACCORD_JUMP_CUT_RISK",
                        severity="warning",
                        message=(
                            f"Posible jump-cut con {prev.shot_id}: mismo plano ({shot.shot_size.value}), "
                            f"mismo angulo ({shot.camera_angle.value}) y mismos sujetos tras corte directo."
                        ),
                        shot_id=shot.shot_id,
                    )
                )


def split_shot_to_clip_limit(shot: Shot, clip_duration_limit: float) -> list[Shot]:
    """Divide deterministamente una toma cuya duracion excede el limite de clip (AC-11)."""
    if shot.clip_duration_target_seconds <= clip_duration_limit:
        return [shot]

    parts: list[Shot] = []
    remaining = shot.clip_duration_target_seconds
    idx = 1
    while remaining > 0:
        dur = round(min(remaining, clip_duration_limit), 2)
        cloned = shot.model_copy(deep=True)
        cloned.shot_id = f"{shot.shot_id}-P{idx}"
        cloned.clip_duration_target_seconds = dur
        cloned.estimated_duration_seconds = dur
        cloned.dramatic_purpose = f"{shot.dramatic_purpose} (parte {idx})"
        cloned.generation_mode = "new_shot" if idx == 1 else "continue_last_video"
        parts.append(cloned)
        remaining = round(remaining - dur, 2)
        idx += 1
    return parts
