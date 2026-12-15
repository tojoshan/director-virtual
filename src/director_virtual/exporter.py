"""Adaptador de exportacion a JSON validado, Markdown legible y CSV (AC-09)."""

from __future__ import annotations

import csv
import io
import json

from director_virtual import SCHEMA_VERSION
from director_virtual.schemas import BeatOutput, ContinuityBible
from director_virtual.store import ProjectRecord


def export_project_json(
    project: ProjectRecord,
    bibles: list[ContinuityBible],
    beats: list[BeatOutput],
) -> str:
    payload = {
        "schema_version": SCHEMA_VERSION,
        "project": {
            "project_id": project.project_id,
            "name": project.name,
            "aspect_ratio": project.aspect_ratio,
            "visual_tone": project.visual_tone,
            "era": project.era,
            "prompt_language": project.prompt_language,
            "target_duration_seconds": project.target_duration_seconds,
            "clip_duration_min": project.clip_duration_min,
            "clip_duration_limit": project.clip_duration_limit,
            "source_text": project.source_text,
        },
        "bibles": [b.model_dump() for b in bibles],
        "beats": [b.model_dump() for b in beats],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)


def export_project_markdown(
    project: ProjectRecord,
    bibles: list[ContinuityBible],
    beats: list[BeatOutput],
) -> str:
    lines: list[str] = [
        f"# {project.name} (`{project.project_id}`)",
        "",
        f"- **Aspect ratio:** {project.aspect_ratio} | **Clip:** {project.clip_duration_min}–{project.clip_duration_limit}s | **Idioma prompt:** {project.prompt_language}",
        "",
        "## Texto fuente",
        "",
        f"> {project.source_text}",
        "",
    ]

    if bibles:
        lines.append("## Biblia de continuidad")
        lines.append("")
        for bible in bibles:
            lines.append(f"### `{bible.id}` (v{bible.version} — Escena {bible.scene_id})")
            if bible.time_and_lighting:
                lines.append(f"- **Tiempo e iluminacion:** {bible.time_and_lighting}")
            if bible.blocking:
                lines.append(f"- **Bloqueo:** {bible.blocking}")
            if bible.cinematic_continuity:
                lines.append(f"- **Continuidad cinematografica:** {bible.cinematic_continuity}")
            for ent in bible.entities:
                lines.append(f"- **`{ent.id}` ({ent.kind}) — {ent.name}:** {ent.canonical_description}")
            lines.append("")

    lines.append("## Secuencia de tomas")
    lines.append("")
    for beat in beats:
        lines.append(f"### Beat `{beat.beat_id}` (Escena `{beat.scene_id}`)")
        lines.append(f"- **Intencion dramatica:** {beat.dramatic_intent}")
        lines.append(f"- **Texto cubierto:** _{beat.source_text}_")
        lines.append("")
        for sh in beat.shots:
            lines.append(
                f"#### {sh.order}. `{sh.shot_id}` (v{sh.version} · `{sh.status.value}` · {sh.clip_duration_target_seconds}s)"
            )
            lines.append(
                f"- **Encuadre:** `{sh.shot_size.value}` | **Angulo:** `{sh.camera_angle.value}` | "
                f"**Camara:** `{sh.camera_movement.type.value}` ({sh.camera_movement.motivation}) | "
                f"**Transicion:** `{sh.transition.value}`"
            )
            lines.append(f"- **Proposito:** {sh.dramatic_purpose}")
            lines.append(f"- **Visual:** {sh.visual_description}")
            lines.append(f"- **Accion sujeto:** {sh.subject_action} | **Movimiento sujeto:** {sh.subject_movement}")
            lines.append(f"- **Prompt ({sh.video_prompt.language} / {sh.video_prompt.target_model}):**")
            lines.append(f"  > {sh.video_prompt.text}")
            lines.append("")

    return "\n".join(lines)


def export_project_csv(beats: list[BeatOutput]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "scene_id",
            "beat_id",
            "order",
            "shot_id",
            "version",
            "status",
            "shot_size",
            "camera_angle",
            "camera_movement_type",
            "camera_movement_motivation",
            "subject_movement",
            "clip_duration_target_seconds",
            "transition",
            "dramatic_purpose",
            "visual_description",
            "video_prompt_language",
            "video_prompt_target_model",
            "video_prompt_text",
        ]
    )
    for beat in beats:
        for sh in beat.shots:
            writer.writerow(
                [
                    sh.scene_id,
                    sh.beat_id,
                    sh.order,
                    sh.shot_id,
                    sh.version,
                    sh.status.value,
                    sh.shot_size.value,
                    sh.camera_angle.value,
                    sh.camera_movement.type.value,
                    sh.camera_movement.motivation,
                    sh.subject_movement,
                    sh.clip_duration_target_seconds,
                    sh.transition.value,
                    sh.dramatic_purpose,
                    sh.visual_description,
                    sh.video_prompt.language,
                    sh.video_prompt.target_model,
                    sh.video_prompt.text,
                ]
            )
    return buf.getvalue()
