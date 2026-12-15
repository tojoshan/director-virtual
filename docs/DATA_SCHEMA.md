# Contrato de Datos (`schema_version = "1.0"`)

La fuente de verdad del esquema vive en [`src/director_virtual/schemas.py`](../src/director_virtual/schemas.py) y se valida automaticamente en las pruebas (`tests/`).

## Estructura principal (`BeatOutput`)

```json
{
  "schema_version": "1.0",
  "project_id": "proj-001",
  "scene_id": "S01",
  "beat_id": "S01-B01",
  "source_span": { "start": 0, "end": 115 },
  "source_text": "El astronauta esta en la puerta de su habitacion de nino, en la casa de sus padres, y se despide nostalgicamente.",
  "dramatic_intent": "Despedida nostalgica de la infancia",
  "continuity_bible_ref": { "id": "bible-S01", "version": 1 },
  "shots": [
    {
      "shot_id": "S01-SH001",
      "scene_id": "S01",
      "beat_id": "S01-B01",
      "source_span": { "start": 0, "end": 115 },
      "is_invented_shot": false,
      "order": 1,
      "dramatic_purpose": "Establecer el umbral entre pasado y futuro",
      "visual_description": "Plano general del astronauta en el umbral de la habitacion infantil.",
      "subject_action": "Permanece inmovil mirando el interior.",
      "shot_size": "wide",
      "camera_angle": "eye_level",
      "camera_movement": { "type": "dolly_in", "motivation": "acercar al espectador a su nostalgia" },
      "subject_movement": "Leve inclinacion de cabeza",
      "estimated_duration_seconds": 6.5,
      "clip_duration_target_seconds": 6.5,
      "transition": "cut",
      "video_prompt": { "text": "...", "language": "en", "target_model": "minimax_h3" },
      "status": "proposed",
      "version": 1,
      "bible_entity_ids": ["CHAR-astronauta", "LOC-habitacion"],
      "bible_version_compiled": 1,
      "reference_assets": [],
      "first_frame": null,
      "last_frame": null,
      "seed_hint": null
    }
  ],
  "open_assumptions": []
}
```

## Reglas deterministas verificadas en `validator.py`

1. `shot_id` y `order` unicos dentro del beat.
2. `clip_duration_target_seconds <= clip_duration_limit` (error si excede; el pipeline divide automaticamente tomas largas con `split_shot_to_clip_limit`).
3. Aviso (`CLIP_DURATION_BELOW_MIN`) si `clip_duration_target_seconds < clip_duration_min` (por defecto `4.0s` para MiniMax H3).
4. Toda toma tiene `source_span` valido salvo que `is_invented_shot = true`.
5. Todos los `bible_entity_ids` existen en la `ContinuityBible` vigente.
6. `camera_movement` y `subject_movement` son campos separados y distintos.
7. Aviso (`LEAKED_BIBLE_ID`) si `video_prompt.text` imprime IDs internos (`CHAR-*`, `LOC-*`, `PROP-*`).
