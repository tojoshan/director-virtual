"""Pruebas de Fase 1: SQLite ProjectStore, proteccion locked, stale, backup, exportadores y FastAPI."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from director_virtual.exporter import (
    export_project_csv,
    export_project_json,
    export_project_markdown,
)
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
    ShotStatus,
    SourceSpan,
    TransitionType,
    VideoPrompt,
)
from director_virtual.store import ProjectStore
from director_virtual.web import create_app


def _make_bible() -> ContinuityBible:
    return ContinuityBible(
        id="bible-S01",
        scene_id="S01",
        version=1,
        entities=[
            BibleEntity(
                id="CHAR-astronauta",
                kind="character",
                name="Astronauta",
                canonical_description="A man in his mid-thirties wearing a dark blue flight suit.",
            )
        ],
        time_and_lighting="Golden hour sunset light.",
    )


def _make_shot(shot_id: str, order: int, text: str, desc: str = "Vista inicial") -> Shot:
    return Shot(
        shot_id=shot_id,
        scene_id="S01",
        beat_id="S01-B01",
        source_span=SourceSpan(start=0, end=len(text)),
        order=order,
        dramatic_purpose="Proposito de prueba",
        visual_description=desc,
        subject_action="Respira hondo",
        shot_size=ShotSize.WIDE if order == 1 else ShotSize.CLOSE_UP,
        camera_angle=CameraAngle.EYE_LEVEL,
        camera_movement=CameraMovement(type=CameraMovementType.STATIC, motivation="contencion"),
        subject_movement="Leve inclinacion de cabeza",
        estimated_duration_seconds=5.0,
        clip_duration_target_seconds=5.0,
        transition=TransitionType.CUT,
        video_prompt=VideoPrompt(text=f"Prompt for {shot_id}", language="en", target_model="minimax_h3"),
        bible_entity_ids=["CHAR-astronauta"],
    )


def test_store_locked_protection_stale_detection_and_backup(tmp_path: Path) -> None:
    db_path = tmp_path / "test.db"
    store = ProjectStore(db_path)
    source = "El astronauta esta en la puerta de su habitacion de nino."
    proj = store.create_project(name="Astronauta", source_text=source)

    bible = store.save_bible(proj.project_id, _make_bible())
    beat = BeatOutput(
        project_id=proj.project_id,
        scene_id="S01",
        beat_id="S01-B01",
        source_span=SourceSpan(start=0, end=len(source)),
        source_text=source,
        dramatic_intent="Despedida nostalgica",
        continuity_bible_ref=ContinuityBibleRef(id=bible.id, version=bible.version),
        shots=[
            _make_shot("S01-SH001", 1, source, "Version original 1"),
            _make_shot("S01-SH002", 2, source, "Version original 2"),
        ],
    )
    store.save_beat_result(proj.project_id, beat)

    # Bloquear S01-SH001 (AC-08)
    store.set_shot_status(proj.project_id, "S01-SH001", ShotStatus.LOCKED)

    # Intentar guardar nueva version de una toma bloqueada debe fallar
    locked_shot = store.get_shot(proj.project_id, "S01-SH001")
    with pytest.raises(ValueError, match="bloqueada"):
        store.save_new_shot_version(proj.project_id, locked_shot)

    # Regenerar el beat completo debe respetar S01-SH001 y versionar S01-SH002
    regen_beat = beat.model_copy(deep=True)
    regen_beat.shots = [
        _make_shot("S01-SH001", 1, source, "Intento de sobrescribir bloqueada"),
        _make_shot("S01-SH002", 2, source, "Nueva version 2"),
    ]
    store.save_beat_result(proj.project_id, regen_beat)

    sh1 = store.get_shot(proj.project_id, "S01-SH001")
    sh2 = store.get_shot(proj.project_id, "S01-SH002")
    assert sh1.visual_description == "Version original 1"
    assert sh1.status == ShotStatus.LOCKED
    assert sh2.visual_description == "Nueva version 2"
    assert sh2.version == 2
    assert len(store.get_shot_history(proj.project_id, "S01-SH002")) == 2

    # Editar texto fuente marca tomas afectadas como stale sin borrarlas (AC-14)
    stale_ids = store.update_source_text(proj.project_id, "El marinero mira el puerto vacio.")
    assert set(stale_ids) == {"S01-SH001", "S01-SH002"}
    assert store.get_shot(proj.project_id, "S01-SH002").status == ShotStatus.STALE

    # Exportaciones JSON, MD y CSV (AC-09)
    proj_updated = store.get_project(proj.project_id)
    bibles = store.get_latest_bibles(proj.project_id)
    beats = store.get_beats_with_shots(proj.project_id)
    json_str = export_project_json(proj_updated, bibles, beats)
    parsed = json.loads(json_str)
    assert parsed["schema_version"] == "1.0"
    assert len(parsed["beats"][0]["shots"]) == 2
    assert "S01-SH001" in export_project_markdown(proj_updated, bibles, beats)
    assert "video_prompt_text" in export_project_csv(beats)

    # Backup / restore en un solo archivo (Seccion 15)
    backup = store.export_backup(proj.project_id)
    store2 = ProjectStore(tmp_path / "restored.db")
    restored_id = store2.import_backup(backup)
    assert restored_id == proj.project_id
    assert len(store2.get_shot_history(restored_id, "S01-SH002")) == 2


def test_fastapi_local_ui_endpoints(tmp_path: Path) -> None:
    app = create_app(db_path=tmp_path / "web.db")
    client = TestClient(app)

    # UI HTML carga
    r_home = client.get("/")
    assert r_home.status_code == 200
    assert "Director Virtual" in r_home.text

    # Crear y listar proyecto
    r_create = client.post(
        "/api/projects",
        json={"name": "Escena 1", "source_text": "El astronauta mira la puerta.", "clip_duration_limit": 8.0},
    )
    assert r_create.status_code == 200
    pid = r_create.json()["project_id"]

    r_list = client.get("/api/projects")
    assert len(r_list.json()) == 1

    # Confirmacion explicita requerida para Gemini
    r_gem = client.post(
        f"/api/projects/{pid}/direct",
        json={"provider": "gemini", "confirm_external": False},
    )
    assert r_gem.status_code == 400

    # Exportacion funciona
    r_exp = client.get(f"/api/projects/{pid}/export/json")
    assert r_exp.status_code == 200
    assert r_exp.json()["schema_version"] == "1.0"

    # Endpoints de llama-server responden
    r_prof = client.get("/api/llama/profiles")
    assert r_prof.status_code == 200
    assert "profiles" in r_prof.json()

    r_st = client.get("/api/llama/status")
    assert r_st.status_code == 200
    assert r_st.json()["state"] in ("stopped", "external_running")


def test_llama_manager_command_builder(tmp_path: Path) -> None:
    from director_virtual.llama_manager import LlamaProfile, build_llama_command, load_profiles

    cfg_path = tmp_path / "profiles.json"
    cfg_path.write_text(
        json.dumps(
            {
                "default_port": 8080,
                "models": [
                    {
                        "id": "gemma4-26b",
                        "label": "Gemma-4-26B",
                        "model": "E:\\Models\\gemma4.gguf",
                        "ctx": 131072,
                        "ngl": 99,
                        "ncmoe": 99,
                        "extra": ["--jinja"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    port, profiles = load_profiles(cfg_path)
    assert port == 8080
    assert len(profiles) == 1
    cmd = build_llama_command(profiles[0], port=8080, ctx_override=16384, reasoning_off=True)
    assert "--n-cpu-moe" in cmd and "99" in cmd
    assert "--reasoning" in cmd and "off" in cmd
    assert "-c" in cmd and "16384" in cmd
    assert isinstance(profiles[0], LlamaProfile)


def test_phase2_preferences_proposals_and_shot_restore(tmp_path: Path) -> None:
    from director_virtual.schemas import DirectorPreferences

    db_path = tmp_path / "phase2.db"
    store = ProjectStore(db_path)
    source = "El astronauta se detiene en el umbral."
    proj = store.create_project(name="Fase2", source_text=source)

    # 1. Preferencias explicitas
    prefs = DirectorPreferences(
        pacing="lento",
        camera_style="contenido",
        detail_shots="frecuentes",
        custom_notes="Evitar zooms",
    )
    store.save_preferences(proj.project_id, prefs)
    loaded_prefs = store.get_preferences(proj.project_id)
    assert loaded_prefs.pacing == "lento"
    assert "Evitar zooms" in loaded_prefs.to_prompt_block()

    # 2. Propuesta principal + bloquear SH001
    bible = _make_bible()
    beat_a = BeatOutput(
        project_id=proj.project_id,
        scene_id="S01",
        beat_id="S01-B01",
        source_span=SourceSpan(start=0, end=len(source)),
        source_text=source,
        dramatic_intent="Clasico",
        continuity_bible_ref=ContinuityBibleRef(id=bible.id, version=1),
        shots=[
            _make_shot("S01-SH001", 1, source, "Clasico 1"),
            _make_shot("S01-SH002", 2, source, "Clasico 2"),
        ],
    )
    store.save_bible(proj.project_id, bible)
    store.save_beat_result(proj.project_id, beat_a)
    store.save_proposal(proj.project_id, style="clasico", label="Principal", bibles=[bible], beats=[beat_a], is_active=True)
    store.set_shot_status(proj.project_id, "S01-SH001", ShotStatus.LOCKED)

    # 3. Propuesta alternativa no sobrescribe activa hasta activarla
    beat_b = beat_a.model_copy(deep=True)
    beat_b.shots = [
        _make_shot("S01-SH001", 1, source, "Contemplativo 1"),
        _make_shot("S01-SH002", 2, source, "Contemplativo 2"),
    ]
    prop_b = store.save_proposal(
        proj.project_id, style="contemplativo", label="Alt Contemplativa", bibles=[bible], beats=[beat_b], is_active=False
    )
    assert store.get_shot(proj.project_id, "S01-SH002").visual_description == "Clasico 2"

    # 4. Activar propuesta B respeta SH001 bloqueada y actualiza SH002 a v2
    store.activate_proposal(proj.project_id, prop_b.proposal_id)
    assert store.get_shot(proj.project_id, "S01-SH001").visual_description == "Clasico 1"
    assert store.get_shot(proj.project_id, "S01-SH002").visual_description == "Contemplativo 2"
    assert store.get_shot(proj.project_id, "S01-SH002").version == 2

    # 5. Restaurar v1 de SH002 crea v3 con el contenido de v1
    restored = store.restore_shot_version(proj.project_id, "S01-SH002", 1)
    assert restored.version == 3
    assert restored.visual_description == "Clasico 2"

    # 6. Endpoints FastAPI de Fase 2
    client = TestClient(create_app(db_path=db_path))
    r_proj = client.get(f"/api/projects/{proj.project_id}")
    assert r_proj.status_code == 200
    body = r_proj.json()
    assert body["preferences"]["pacing"] == "lento"
    assert len(body["proposals"]) == 2

    r_hist = client.get(f"/api/projects/{proj.project_id}/shots/S01-SH002/history")
    assert r_hist.status_code == 200
    assert len(r_hist.json()) == 3

    r_prefs = client.put(
        f"/api/projects/{proj.project_id}/preferences",
        json={"pacing": "dinamico", "camera_style": "expresivo", "detail_shots": "minimos", "custom_notes": ""},
    )
    assert r_prefs.status_code == 200
    assert r_prefs.json()["pacing"] == "dinamico"

    # 7. Active-job endpoint cuando no hay tarea corriendo
    r_aj = client.get(f"/api/projects/{proj.project_id}/active-job")
    assert r_aj.status_code == 200
    assert r_aj.json() == {"active": False, "job": None}


def test_phase3_bible_update_stale_raccord_and_recompile(tmp_path: Path) -> None:
    from director_virtual.validator import validate_beat_output

    db_path = tmp_path / "phase3.db"
    store = ProjectStore(db_path)
    source = "Elena y Marcos conversan en la cocina."
    proj = store.create_project(name="Dialogo", source_text=source)

    bible = ContinuityBible(
        id="bible-S01",
        scene_id="S01",
        version=1,
        entities=[
            BibleEntity(id="CHAR-elena", kind="character", name="Elena", canonical_description="Woman in a green sweater."),
            BibleEntity(id="CHAR-marcos", kind="character", name="Marcos", canonical_description="Man in a grey jacket."),
        ],
        time_and_lighting="Soft morning kitchen light.",
        cinematic_continuity="",
    )
    store.save_bible(proj.project_id, bible)

    sh1 = _make_shot("S01-SH001", 1, source, "Plano medio Elena")
    sh1.shot_size = ShotSize.MEDIUM
    sh1.bible_entity_ids = ["CHAR-elena"]
    sh2 = _make_shot("S01-SH002", 2, source, "Segundo plano medio Elena identico")
    sh2.shot_size = ShotSize.MEDIUM
    sh2.bible_entity_ids = ["CHAR-elena"]

    beat = BeatOutput(
        project_id=proj.project_id,
        scene_id="S01",
        beat_id="S01-B01",
        source_span=SourceSpan(start=0, end=len(source)),
        source_text=source,
        dramatic_intent="Tension contenida",
        continuity_bible_ref=ContinuityBibleRef(id=bible.id, version=1),
        shots=[sh1, sh2],
    )
    store.save_beat_result(proj.project_id, beat)

    # Chequeos de raccord detectan falta de eje en dialogo + riesgo de jump-cut
    rep = validate_beat_output(beat, bible)
    warn_codes = {w.code for w in rep.warnings}
    assert "RACCORD_MISSING_AXIS" in warn_codes
    assert "RACCORD_JUMP_CUT_RISK" in warn_codes

    # Bloquear SH001 y editar la biblia via API -> SH002 pasa a stale, SH001 queda en locked_conflicts
    store.set_shot_status(proj.project_id, "S01-SH001", ShotStatus.LOCKED)
    client = TestClient(create_app(db_path=db_path))
    r_bib = client.put(
        f"/api/projects/{proj.project_id}/bibles/S01",
        json={
            "entities": [
                {"id": "CHAR-elena", "kind": "character", "name": "Elena", "canonical_description": "Woman in a dark blue coat."},
                {"id": "CHAR-marcos", "kind": "character", "name": "Marcos", "canonical_description": "Man in a grey jacket."},
            ],
            "time_and_lighting": "Cool overcast morning light.",
            "blocking": "Elena left, Marcos right.",
            "cinematic_continuity": "180-degree axis across the kitchen table; Elena looks screen right.",
        },
    )
    assert r_bib.status_code == 200
    body = r_bib.json()
    assert body["bible"]["version"] == 2
    assert body["marked_stale"] == ["S01-SH002"]
    assert body["locked_conflicts"] == ["S01-SH001"]

    # Recompilar prompt de SH002 inyecta la nueva descripcion canonica en formato MiniMax H3 (EN) sin volver a espanol
    r_rec = client.post(
        f"/api/projects/{proj.project_id}/shots/S01-SH002/recompile-prompt",
        json={"use_llm": False},
    )
    assert r_rec.status_code == 200
    sh2_new = r_rec.json()
    assert sh2_new["bible_version_compiled"] == 2
    assert sh2_new["video_prompt"]["language"] == "en"
    assert "dark blue coat" in sh2_new["video_prompt"]["text"]
    assert "subject_definitions:" in sh2_new["video_prompt"]["text"]
    assert "Segundo plano medio Elena identico" not in sh2_new["video_prompt"]["text"]


def test_phase4_wan2gp_h3_and_flux_klein_queue(tmp_path: Path) -> None:
    from director_virtual.wan2gp_compiler import (
        FLUX_KLEIN_DEFAULT_MODEL_TYPE,
        MINIMAX_H3_DEFAULT_MODEL_TYPE,
        MINIMAX_H3_FUSION_8STEP_LORA,
        build_wan2gp_queue,
        round_h3_frames,
    )

    assert round_h3_frames(4.0) == 90
    assert round_h3_frames(5.0) == 124
    assert round_h3_frames(15.0) == 362

    db_path = tmp_path / "phase4.db"
    store = ProjectStore(db_path)
    source = "El astronauta se despide en la puerta."
    proj = store.create_project(name="H3Test", source_text=source, aspect_ratio="16:9")
    bible = _make_bible()
    store.save_bible(proj.project_id, bible)
    beat = BeatOutput(
        project_id=proj.project_id,
        scene_id="S01",
        beat_id="S01-B01",
        source_span=SourceSpan(start=0, end=len(source)),
        source_text=source,
        dramatic_intent="Despedida",
        continuity_bible_ref=ContinuityBibleRef(id=bible.id, version=1),
        shots=[
            _make_shot("S01-SH001", 1, source, "Plano general"),
            _make_shot("S01-SH002", 2, source, "Primer plano"),
        ],
    )
    store.save_beat_result(proj.project_id, beat)

    queue = build_wan2gp_queue(
        proj,
        [bible],
        [beat],
        mode="ref2va",
        include_asset_jobs=True,
        include_first_frame_jobs=True,
        continue_subsequent_shots=True,
    )
    # 1 asset Flux Klein + 1 first frame Flux Klein (solo SH001 porque SH002 continua video) + 2 H3 video
    assert len(queue) == 4
    assert all(t["params"]["prompt_enhancer"] == "" for t in queue)

    # Asset Flux 3 Klein 5.6B (16 steps, guidance_scale=1, image_mode=1)
    assert queue[0]["params"]["model_type"] == FLUX_KLEIN_DEFAULT_MODEL_TYPE
    assert queue[0]["params"]["model_type"] == "flux3_klein"
    assert queue[0]["params"]["num_inference_steps"] == 16
    assert queue[0]["params"]["guidance_scale"] == 1
    assert queue[0]["params"]["resolution"] == "1024x1024"

    # First frame Flux 3 Klein a 480p con image_refs del asset
    assert queue[1]["params"]["model_type"] == FLUX_KLEIN_DEFAULT_MODEL_TYPE
    assert queue[1]["params"]["num_inference_steps"] == 16
    assert queue[1]["params"]["resolution"] == "832x480"
    assert "image_refs" in queue[1]["params"]

    # Video 1: MiniMax H3 Singularity V2 Ref2VA 33B + Lightx2v Ref2V Fusion 8 Steps v1.0
    v1 = queue[2]["params"]
    assert v1["model_type"] == MINIMAX_H3_DEFAULT_MODEL_TYPE
    assert v1["resolution"] == "832x480"
    assert v1["num_inference_steps"] == 8
    assert v1["guidance_scale"] == 1
    assert v1["flow_shift"] == 12
    assert v1["sample_solver"] == "euler"
    assert v1["activated_loras"] == [MINIMAX_H3_FUSION_8STEP_LORA]
    assert v1["video_length"] == 124
    assert "subject_definitions:" in v1["prompt"]
    assert "retention_analysis:" in v1["prompt"]
    assert "detailed_description:" in v1["prompt"]
    assert "overall_soundscape:" in v1["prompt"]
    assert "non_diegetic_music: N/A" in v1["prompt"]
    assert "No spoken dialogue" in v1["prompt"]
    assert "No music" in v1["prompt"]
    assert "\n\n" not in v1["prompt"]

    # Video 2: continuar ultimo video
    v2 = queue[3]["params"]
    assert "[video continuation]" in v2["prompt"]

    # Endpoint FastAPI
    client = TestClient(create_app(db_path=db_path))
    r_wgp = client.get(f"/api/projects/{proj.project_id}/export-wan2gp?mode=ref2va&resolution=832x480&include_assets=true")
    assert r_wgp.status_code == 200
    data = r_wgp.json()
    assert isinstance(data, list)
    assert len(data) == 3  # 1 asset + 2 videos


def test_phase5_wan2gp_adapter_packaging_and_job_store(tmp_path: Path) -> None:
    import zipfile

    from director_virtual.wan2gp_adapter import Wan2GPAdapter, build_wan2gp_command, package_queue_zip

    # 1. Empaquetado queue.zip con queue.json valido
    zip_path = tmp_path / "queue.zip"
    tasks = [{"id": 1, "params": {"model_type": "minimax_h3_singularity_v2", "prompt": "summary: test"}}]
    package_queue_zip(tasks, zip_path)
    with zipfile.ZipFile(zip_path, "r") as zf:
        assert "queue.json" in zf.namelist()
        loaded = json.loads(zf.read("queue.json").decode("utf-8"))
        assert loaded[0]["params"]["model_type"] == "minimax_h3_singularity_v2"

    # 2. Comando CLI headless con --process, --output-dir y --dry-run
    fake_wgp = tmp_path / "Wan2GP"
    cmd = build_wan2gp_command(zip_path, tmp_path / "out", wan2gp_dir=fake_wgp, dry_run=True)
    assert "--process" in cmd
    assert "--output-dir" in cmd
    assert "--dry-run" in cmd

    # 3. Persistencia de vinculo shot_id <-> trabajo Wan2GP en SQLite
    db_path = tmp_path / "phase5.db"
    store = ProjectStore(db_path)
    proj = store.create_project(name="WGP", source_text="Texto de prueba.")
    store.create_wan2gp_job(
        job_id="wgp-001",
        project_id=proj.project_id,
        shot_id="S01-SH001",
        shot_version=2,
        mode="ref2va",
        resolution="832x480",
        dry_run=True,
        queue_zip_path=str(zip_path),
        output_dir=str(tmp_path / "out"),
        log_path=str(tmp_path / "wgp.log"),
    )
    updated = store.update_wan2gp_job("wgp-001", status="completed", result_files=["out/clip1.mp4"])
    assert updated["status"] == "completed"
    assert updated["result_files"] == ["out/clip1.mp4"]
    assert updated["shot_version"] == 2

    # 4. Endpoints de estado y listado de trabajos Wan2GP
    client = TestClient(create_app(db_path=db_path, wan2gp_dir=fake_wgp))
    r_st = client.get("/api/wan2gp/status")
    assert r_st.status_code == 200
    assert r_st.json()["ready"] is False
    r_jobs = client.get(f"/api/projects/{proj.project_id}/wan2gp/jobs")
    assert r_jobs.status_code == 200
    assert len(r_jobs.json()) == 1
    assert Wan2GPAdapter(wan2gp_dir=fake_wgp).is_running() is False


def test_phase6_visual_references_upload_and_media_serving(tmp_path: Path, monkeypatch) -> None:
    import base64

    monkeypatch.chdir(tmp_path)
    db_path = tmp_path / "phase6.db"
    store = ProjectStore(db_path)
    source = "El astronauta mira la puerta."
    proj = store.create_project(name="Refs", source_text=source)
    bible = _make_bible()
    store.save_bible(proj.project_id, bible)
    beat = BeatOutput(
        project_id=proj.project_id,
        scene_id="S01",
        beat_id="S01-B01",
        source_span=SourceSpan(start=0, end=len(source)),
        source_text=source,
        dramatic_intent="Despedida",
        continuity_bible_ref=ContinuityBibleRef(id=bible.id, version=1),
        shots=[_make_shot("S01-SH001", 1, source, "Plano general")],
    )
    store.save_beat_result(proj.project_id, beat)

    # 1x1 PNG valido en base64
    png_1x1 = base64.b64encode(
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc`\x00\x00\x00\x02\x00\x01\xe2!\xbc3"
        b"\x00\x00\x00\x00IEND\xaeB`\x82"
    ).decode("ascii")

    client = TestClient(create_app(db_path=db_path))
    r_up = client.post(
        f"/api/projects/{proj.project_id}/assets/upload",
        json={
            "filename": "astronauta_ref.png",
            "data_base64": f"data:image/png;base64,{png_1x1}",
            "kind": "character",
            "scene_id": "S01",
            "entity_id": "CHAR-astronauta",
            "shot_id": "S01-SH001",
            "slot": "first_frame",
        },
    )
    assert r_up.status_code == 200
    asset_path = r_up.json()["asset"]["path"]
    assert Path(asset_path).parent.name == "first_frames"
    assert Path(asset_path).parent.parent.name == proj.project_id

    # Verificar que se sirve por /api/media y bloquea rutas fuera de out/
    r_img = client.get("/api/media", params={"path": asset_path})
    assert r_img.status_code == 200
    r_forbid = client.get("/api/media", params={"path": str(db_path)})
    assert r_forbid.status_code == 403

    # Verificar que quedo vinculado en biblia (visual_references) y toma (first_frame) y que expone minimax_h3_prompts
    proj_data = client.get(f"/api/projects/{proj.project_id}").json()
    assert len(proj_data["bibles"][0]["visual_references"]) == 1
    assert proj_data["beats"][0]["shots"][0]["first_frame"] == asset_path
    assert "S01-SH001" in proj_data["minimax_h3_prompts"]
    assert "subject_definitions:" in proj_data["minimax_h3_prompts"]["S01-SH001"]

    # Cambiar generation_mode a continue_last_video actualiza la vista H3 y omite first frame en Paso 2
    r_mode = client.patch(
        f"/api/projects/{proj.project_id}/shots/S01-SH001",
        json={"generation_mode": "continue_last_video"},
    )
    assert r_mode.status_code == 200
    assert r_mode.json()["generation_mode"] == "continue_last_video"
    proj_data2 = client.get(f"/api/projects/{proj.project_id}").json()
    assert "[video continuation]" in proj_data2["minimax_h3_prompts"]["S01-SH001"]

    # Auto-sanitizacion de IDs filtrados + regeneracion puntual con semilla nueva
    from director_virtual.wan2gp_compiler import build_flux3_asset_tasks, build_flux3_first_frame_tasks, compile_minimax_h3_prompt

    leaked_shot = _make_shot("S01-SH007", 1, source, "Test")
    leaked_shot.video_prompt.text = "A quiet scene with CHAR-astronauta standing still."
    h3_clean = compile_minimax_h3_prompt(leaked_shot, bible, mode="ref2va")
    assert "CHAR-astronauta" not in h3_clean
    assert "dark blue flight suit" in h3_clean

    asset_task = build_flux3_asset_tasks(proj, [bible], entity_id="CHAR-astronauta", seed=777123)
    assert len(asset_task) == 1
    assert asset_task[0]["params"]["seed"] == 777123

    ff_task = build_flux3_first_frame_tasks(proj, [bible], [beat], shot_id="S01-SH001", seed=999456)
    assert len(ff_task) == 1
    assert ff_task[0]["params"]["seed"] == 999456


def test_minimax_h3_prompt_check_retention_and_soundscape() -> None:
    from director_virtual.wan2gp_compiler import compile_minimax_h3_prompt, validate_minimax_h3_prompt

    bible = _make_bible()
    bible.entities[0].retention_mode = "attribute_transfer"
    shot = _make_shot("S01-SH001", 1, "Texto", "Vista")
    shot.soundscape = "Rain tapping softly against glass and distant thunder"

    h3 = compile_minimax_h3_prompt(shot, bible, mode="ref2va", allow_dialogue=False, allow_music=False)
    assert "attribute_transfer" in h3
    assert "Rain tapping softly against glass and distant thunder." in h3
    chk = validate_minimax_h3_prompt(h3, allow_dialogue=False, allow_music=False)
    assert chk["is_valid"] is True
    assert chk["issues"] == []

    # Prompt invalido con linea en blanco, salto de <Picture 3> y dialogo prohibido
    bad_h3 = (
        "subject_definitions: <Subject 1> from <Picture 3>\n\n"
        "summary: test\n"
        "retention_analysis: none\n"
        "detailed_description: <d>[English] Hello</d>\n"
        "overall_soundscape: wind\n"
        "non_diegetic_music: piano"
    )
    bad_chk = validate_minimax_h3_prompt(bad_h3, allow_dialogue=False, allow_music=False)
    codes = {i["code"] for i in bad_chk["issues"]}
    assert bad_chk["is_valid"] is False
    assert "H3_BLANK_LINE" in codes
    assert "H3_MISSING_SHOT1" in codes
    assert "H3_PICTURE_GAPS" in codes
    assert "H3_DIALOGUE_TAG_FORBIDDEN" in codes
    assert "H3_MUSIC_NOT_NA" in codes


def test_cancel_job_endpoint(tmp_path: Path, monkeypatch) -> None:
    import time

    from director_virtual import web as web_mod
    from director_virtual.pipeline import JobCancelledError

    db_path = tmp_path / "cancel.db"
    client = TestClient(create_app(db_path=db_path))

    # 404 para job inexistente
    r_missing = client.post("/api/jobs/job-nope/cancel")
    assert r_missing.status_code == 404

    # Crear proyecto y simular pipeline lento que respeta cancel_event
    r_create = client.post(
        "/api/projects",
        json={"name": "Cancel Test", "source_text": "Una escena corta para probar cancelacion."},
    )
    assert r_create.status_code == 200
    pid = r_create.json()["project_id"]

    def fake_slow_pipeline(source_text, provider, config=None, on_progress=None, cancel_event=None):
        if on_progress:
            on_progress({"stage": "stage1", "message": "Trabajando...", "percent": 20})
        for _ in range(50):
            if cancel_event is not None and cancel_event.is_set():
                raise JobCancelledError("Detenido en test")
            time.sleep(0.02)
        raise AssertionError("El pipeline debio cancelarse antes de terminar")

    monkeypatch.setattr(web_mod, "run_staged_pipeline", fake_slow_pipeline)

    r_start = client.post(f"/api/projects/{pid}/direct-job", json={"provider": "llamacpp"})
    assert r_start.status_code == 200
    job_id = r_start.json()["job_id"]

    r_cancel = client.post(f"/api/jobs/{job_id}/cancel")
    assert r_cancel.status_code == 200
    assert r_cancel.json()["status"] == "cancelled"

    # Verificar que el estado persiste como cancelled y active-job queda vacio
    time.sleep(0.08)
    r_get = client.get(f"/api/jobs/{job_id}")
    assert r_get.status_code == 200
    assert r_get.json()["status"] == "cancelled"
    r_active = client.get(f"/api/projects/{pid}/active-job")
    assert r_active.json()["active"] is False


def test_flux3_variant_entity_inherits_parent_reference(tmp_path: Path) -> None:
    from director_virtual.schemas import ReferenceAsset
    from director_virtual.wan2gp_compiler import build_flux3_asset_tasks

    db_path = tmp_path / "variant.db"
    store = ProjectStore(db_path)
    proj = store.create_project(name="Chofer", source_text="El chofer maneja cansado.")
    parent_img = tmp_path / "char01.jpg"
    parent_img.write_bytes(b"fake-jpg")

    bible = ContinuityBible(
        id="bible-S01",
        scene_id="S01",
        version=1,
        entities=[
            BibleEntity(id="CHAR-01", kind="character", name="Chofer", canonical_description="Man in his 40s wearing a grey jacket."),
            BibleEntity(id="CHAR-01-STATE", kind="character", name="Chofer agobiado", canonical_description="Same man looking exhausted, sweat on brow."),
        ],
        visual_references=[
            ReferenceAsset(asset_id="ref-1", entity_id="CHAR-01", kind="character", path=str(parent_img)),
        ],
    )
    tasks = build_flux3_asset_tasks(proj, [bible])
    assert len(tasks) == 1
    params = tasks[0]["params"]
    assert params["image_refs"] == [str(parent_img)]
    assert params["video_prompt_type"] == "I"
    assert "<ref_image_0>" in params["prompt"]


def test_minimax_h3_prompt_stays_pure_english_with_spanish_direction_fields() -> None:
    from director_virtual.wan2gp_compiler import compile_minimax_h3_prompt

    bible = ContinuityBible(
        id="bible-S01",
        scene_id="S01",
        version=1,
        entities=[
            BibleEntity(
                id="CHAR-01",
                kind="character",
                name="El chofer",
                canonical_description="Hombre de 45 anos con camisa blanca y sudor en el rostro.",
            )
        ],
    )
    sh = _make_shot("S01-SH001", 1, "El chofer espera en el peaje.", "Plano medio")
    sh.bible_entity_ids = ["CHAR-01"]
    sh.dramatic_purpose = "Mostrar la impaciencia del chofer bajo el calor."
    sh.camera_movement.motivation = "Acercar la camara hacia la mirada cansada."
    sh.subject_movement = "El hombre limpia el sudor de su frente."
    sh.soundscape = "Ruido del motor y viento seco."
    sh.video_prompt.language = "en"
    sh.video_prompt.text = "A weathered driver in his mid-40s wipes sweat from his brow inside a sunlit cab."

    h3 = compile_minimax_h3_prompt(sh, bible, mode="ref2va", has_first_frame=True)
    for spanish_word in ("impaciencia", "Acercar", "limpia", "Hombre", "Ruido", "chofer"):
        assert spanish_word not in h3
    assert "weathered driver in his mid-40s" in h3
    assert "referenced character from <Picture 2>" in h3


def test_first_frame_approval_unapproved_regen_and_recompile_all(tmp_path: Path) -> None:
    import time

    from director_virtual.wan2gp_compiler import build_flux3_first_frame_tasks

    db_path = tmp_path / "ff_approval.db"
    store = ProjectStore(db_path)
    source = "El chofer espera en el peaje."
    proj = store.create_project(name="Peaje", source_text=source)
    bible = _make_bible()
    store.save_bible(proj.project_id, bible)

    sh1 = _make_shot("S01-SH001", 1, source, "Toma 1")
    sh1.first_frame = "out/ff1.jpg"
    sh1.first_frame_status = "approved"
    sh2 = _make_shot("S01-SH002", 2, source, "Toma 2")
    sh2.first_frame = "out/ff2.jpg"
    sh2.first_frame_status = "rejected"
    sh3 = _make_shot("S01-SH003", 3, source, "Toma 3")
    sh3.first_frame = None
    sh3.first_frame_status = "pending"

    beat = BeatOutput(
        project_id=proj.project_id,
        scene_id="S01",
        beat_id="S01-B01",
        source_span=SourceSpan(start=0, end=len(source)),
        source_text=source,
        dramatic_intent="Espera",
        continuity_bible_ref=ContinuityBibleRef(id=bible.id, version=1),
        shots=[sh1, sh2, sh3],
    )
    store.save_beat_result(proj.project_id, beat)

    # only_unapproved=True debe omitir SH001 (aprobado) y regenerar SH002 (desaprobado) y SH003 (pendiente)
    tasks = build_flux3_first_frame_tasks(proj, [bible], [beat], only_unapproved=True)
    out_names = [t["params"]["output_filename"] for t in tasks]
    assert len(tasks) == 2
    assert any("S01-SH002" in n for n in out_names)
    assert any("S01-SH003" in n for n in out_names)
    assert all(t["params"]["seed"] == -1 for t in tasks)

    # API: aprobar SH002 + regenerar todos los prompts H3 en segundo plano
    client = TestClient(create_app(db_path=db_path))
    r_patch = client.patch(
        f"/api/projects/{proj.project_id}/shots/S01-SH002",
        json={"first_frame_status": "approved"},
    )
    assert r_patch.status_code == 200
    assert r_patch.json()["first_frame_status"] == "approved"

    r_recomp = client.post(
        f"/api/projects/{proj.project_id}/recompile-all-prompts",
        json={"use_llm": False},
    )
    assert r_recomp.status_code == 200
    job_id = r_recomp.json()["job_id"]
    for _ in range(30):
        st = client.get(f"/api/jobs/{job_id}").json()
        if st["status"] != "running":
            break
        time.sleep(0.02)
    assert st["status"] == "completed"


def test_windows_job_object_kills_child_when_parent_dies() -> None:
    import os
    import subprocess
    import sys
    import time

    if os.name != "nt":
        return

    parent_code = (
        "import subprocess, sys, time; "
        "from director_virtual.llama_manager import attach_kill_on_close; "
        "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], "
        "creationflags=subprocess.CREATE_NO_WINDOW); "
        "ok = attach_kill_on_close(c.pid); "
        "print(f'{ok} {c.pid}', flush=True); "
        "time.sleep(60)"
    )
    parent = subprocess.Popen([sys.executable, "-c", parent_code], stdout=subprocess.PIPE, text=True)
    assert parent.stdout is not None
    line = parent.stdout.readline().strip()
    ok_str, cpid = line.split()
    assert ok_str == "True"

    # Simular cierre brusco de la ventana .bat (matar proceso padre)
    parent.kill()
    parent.wait(timeout=5)
    time.sleep(0.4)

    chk = subprocess.run(["tasklist", "/FI", f"PID eq {cpid}"], capture_output=True, text=True)
    assert cpid not in chk.stdout





