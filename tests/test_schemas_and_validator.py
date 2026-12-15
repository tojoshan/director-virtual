"""Pruebas unitarias de esquemas, validacion determinista y pipeline mockeado."""

from __future__ import annotations

from pathlib import Path

from director_virtual.llm_provider import LLMCallMetrics, LLMProvider
from director_virtual.pipeline import PipelineConfig, run_staged_pipeline
from director_virtual.schemas import (
    BeatOutput,
    BibleEntity,
    CameraAngle,
    CameraMovement,
    CameraMovementType,
    ContinuityBible,
    ContinuityBibleRef,
    Shot,
    ShotSize,
    SourceSpan,
    Stage1BeatDraft,
    Stage1SceneDraft,
    Stage1SegmentationResult,
    Stage2AnalysisResult,
    Stage3CoveragePlanResult,
    Stage3ShotPlanItem,
    Stage4ShotDetailResult,
    Stage6CompiledPromptResult,
    TransitionType,
    VideoPrompt,
)
from director_virtual.validator import split_shot_to_clip_limit, validate_beat_output


def _sample_bible() -> ContinuityBible:
    return ContinuityBible(
        id="bible-S01",
        scene_id="S01",
        version=1,
        entities=[
            BibleEntity(
                id="CHAR-astronauta",
                kind="character",
                name="Astronauta",
                canonical_description="A weary astronaut in his 30s wearing a worn white flight jacket.",
            ),
            BibleEntity(
                id="LOC-habitacion",
                kind="location",
                name="Habitacion infantil",
                canonical_description="A dim childhood bedroom at night with a window on the left and a wooden shelf on the right.",
            ),
        ],
        time_and_lighting="Night, cool moonlight through the left window.",
    )


def _sample_shot(**overrides) -> Shot:
    data = dict(
        shot_id="S01-SH001",
        scene_id="S01",
        beat_id="S01-B01",
        source_span=SourceSpan(start=0, end=60),
        order=1,
        dramatic_purpose="Establecer la habitacion como espacio emocional",
        visual_description="Vista general de la habitacion infantil, de noche.",
        subject_action="Ninguna; espacio vacio.",
        shot_size=ShotSize.WIDE,
        camera_angle=CameraAngle.EYE_LEVEL,
        camera_movement=CameraMovement(type=CameraMovementType.SLOW_PAN, motivation="descubrir objetos"),
        subject_movement="none",
        estimated_duration_seconds=5.0,
        clip_duration_target_seconds=5.0,
        transition=TransitionType.CUT,
        video_prompt=VideoPrompt(text="Wide shot of a dim childhood bedroom at night.", language="en"),
        bible_entity_ids=["LOC-habitacion"],
    )
    data.update(overrides)
    return Shot(**data)


def test_valid_beat_passes_deterministic_validation() -> None:
    bible = _sample_bible()
    beat = BeatOutput(
        project_id="p1",
        scene_id="S01",
        beat_id="S01-B01",
        source_span=SourceSpan(start=0, end=60),
        source_text="El astronauta esta en la puerta de su habitacion de nino.",
        dramatic_intent="Despedida nostalgica",
        continuity_bible_ref=ContinuityBibleRef(id=bible.id, version=bible.version),
        shots=[_sample_shot()],
    )
    report = validate_beat_output(beat, bible, clip_duration_limit=10.0)
    assert report.is_valid
    assert report.errors == []


def test_validator_catches_clip_limit_unknown_entity_and_camera_conflation() -> None:
    bible = _sample_bible()
    bad_shot = _sample_shot(
        clip_duration_target_seconds=18.0,
        bible_entity_ids=["PROP-inexistente"],
        subject_movement="slow_pan",
        source_span=None,
        is_invented_shot=False,
    )
    beat = BeatOutput(
        project_id="p1",
        scene_id="S01",
        beat_id="S01-B01",
        source_span=SourceSpan(start=0, end=60),
        source_text="Texto",
        dramatic_intent="Intencion",
        continuity_bible_ref=ContinuityBibleRef(id=bible.id, version=bible.version),
        shots=[bad_shot],
    )
    report = validate_beat_output(beat, bible, clip_duration_limit=10.0)
    codes = {e.code for e in report.errors}
    assert "CLIP_DURATION_EXCEEDED" in codes
    assert "UNKNOWN_BIBLE_ENTITY" in codes
    assert "CAMERA_SUBJECT_MOVEMENT_CONFLATED" in codes
    assert "MISSING_SOURCE_SPAN" in codes


def test_validator_warns_on_short_clip_and_leaked_bible_id() -> None:
    bible = _sample_bible()
    shot = _sample_shot(
        clip_duration_target_seconds=2.0,
        video_prompt=VideoPrompt(text="Wide shot of LOC-habitacion at night.", language="en"),
    )
    beat = BeatOutput(
        project_id="p1",
        scene_id="S01",
        beat_id="S01-B01",
        source_span=SourceSpan(start=0, end=60),
        source_text="Texto",
        dramatic_intent="Intencion",
        continuity_bible_ref=ContinuityBibleRef(id=bible.id, version=bible.version),
        shots=[shot],
    )
    report = validate_beat_output(beat, bible, clip_duration_min=4.0, clip_duration_limit=10.0)
    warn_codes = {w.code for w in report.warnings}
    assert "CLIP_DURATION_BELOW_MIN" in warn_codes
    assert "LEAKED_BIBLE_ID" in warn_codes


def test_split_shot_to_clip_limit() -> None:
    long_shot = _sample_shot(estimated_duration_seconds=14.0, clip_duration_target_seconds=14.0)
    parts = split_shot_to_clip_limit(long_shot, clip_duration_limit=6.0)
    assert len(parts) == 3
    assert [p.clip_duration_target_seconds for p in parts] == [6.0, 6.0, 2.0]
    assert all(p.clip_duration_target_seconds <= 6.0 for p in parts)


class _MockLLMProvider(LLMProvider):
    def health_check(self) -> dict:
        return {"status_code": 200, "health": {"status": "ok"}}

    def generate_structured(self, *, stage, system_prompt, user_prompt, response_model, **kwargs):
        metric = LLMCallMetrics(model="mock", stage=stage, elapsed_seconds=0.01)
        if response_model is Stage1SegmentationResult:
            return (
                Stage1SegmentationResult(
                    scenes=[
                        Stage1SceneDraft(
                            scene_id="S01",
                            title="Despedida",
                            location="Habitacion infantil",
                            time_of_day="noche",
                            beats=[
                                Stage1BeatDraft(
                                    beat_id="S01-B01",
                                    summary="El astronauta se despide",
                                    excerpt="El astronauta esta en la puerta de su habitacion de nino.",
                                )
                            ],
                        )
                    ]
                ),
                metric,
            )
        if response_model is Stage2AnalysisResult:
            return (
                Stage2AnalysisResult(
                    dramatic_intent="Despedida nostalgica de la infancia",
                    emotional_arc="contemplacion -> aceptacion",
                    required_visual_information=["espacio infantil", "rostro del astronauta"],
                    entities=_sample_bible().entities,
                    time_and_lighting="Luz lunar fria por la ventana izquierda",
                ),
                metric,
            )
        if response_model is Stage3CoveragePlanResult:
            return (
                Stage3CoveragePlanResult(
                    rhythm_justification="Dos planos pausados para sostener la nostalgia.",
                    shots=[
                        Stage3ShotPlanItem(
                            order=1,
                            dramatic_purpose="Establecer la habitacion",
                            shot_size=ShotSize.WIDE,
                            camera_angle=CameraAngle.EYE_LEVEL,
                            estimated_duration_seconds=5.0,
                            bible_entity_ids=["LOC-habitacion"],
                        ),
                        Stage3ShotPlanItem(
                            order=2,
                            dramatic_purpose="Mostrar la reaccion del astronauta",
                            shot_size=ShotSize.CLOSE_UP,
                            camera_angle=CameraAngle.THREE_QUARTER,
                            estimated_duration_seconds=5.0,
                            bible_entity_ids=["CHAR-astronauta"],
                        ),
                    ],
                ),
                metric,
            )
        if response_model is Stage4ShotDetailResult:
            return (
                Stage4ShotDetailResult(
                    visual_description="El astronauta observa el cuarto en silencio.",
                    subject_action="Respira hondo y baja la mirada.",
                    camera_movement=CameraMovement(type=CameraMovementType.DOLLY_IN, motivation="acercarse a la emocion"),
                    subject_movement="Leve inclinacion de cabeza",
                ),
                metric,
            )
        if response_model is Stage6CompiledPromptResult:
            return Stage6CompiledPromptResult(text="A weary astronaut stands at the doorway at night.", language="en"), metric
        raise AssertionError(f"Unexpected response_model: {response_model}")


def test_staged_pipeline_end_to_end_and_resume(tmp_path: Path) -> None:
    text = "El astronauta esta en la puerta de su habitacion de nino."
    provider = _MockLLMProvider()
    cfg = PipelineConfig(clip_duration_limit=10.0)
    res1 = run_staged_pipeline(text, provider, config=cfg, work_dir=tmp_path)
    assert len(res1.beats) == 1
    assert len(res1.beats[0].shots) == 2
    assert res1.validations["S01-B01"].is_valid
    assert len(res1.metrics) == 7  # 1 seg + 1 analysis + 1 plan + 2 detail + 2 prompt

    # Re-ejecutar con el mismo work_dir reutiliza cache (0 llamadas nuevas al LLM)
    res2 = run_staged_pipeline(text, provider, config=cfg, work_dir=tmp_path)
    assert len(res2.metrics) == 0
    assert len(res2.beats[0].shots) == 2


def test_pipeline_emits_progress_events() -> None:
    events: list[dict] = []
    run_staged_pipeline(
        "El astronauta esta en la puerta de su habitacion de nino.",
        _MockLLMProvider(),
        config=PipelineConfig(clip_duration_limit=10.0),
        on_progress=events.append,
    )
    stages = [e["stage"] for e in events]
    assert "stage1_segmentation" in stages
    assert "stage2_analysis" in stages
    assert "stage3_coverage" in stages
    assert "stage4_detail" in stages
    assert "stage6_prompt" in stages
    assert "stage5_validation" in stages
    assert stages[-1] == "done"
    assert events[-1]["percent"] == 100


def test_pipeline_cancellation_stops_immediately() -> None:
    import threading
    import pytest
    from director_virtual.pipeline import JobCancelledError

    ev = threading.Event()
    ev.set()
    with pytest.raises(JobCancelledError):
        run_staged_pipeline(
            "El astronauta esta en la puerta.",
            _MockLLMProvider(),
            config=PipelineConfig(clip_duration_limit=10.0),
            cancel_event=ev,
        )
