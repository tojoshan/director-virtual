"""CLI de Director Virtual (Fase 0 + Fase 1 MVP)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

from director_virtual.eval_harness import run_evaluation
from director_virtual.exporter import (
    export_project_csv,
    export_project_json,
    export_project_markdown,
)
from director_virtual.llama_manager import DEFAULT_LLAMA_EXE, DEFAULT_PROFILES_PATH, LlamaServerManager
from director_virtual.llm_provider import GeminiProvider, LLMProvider, LlamaCppProvider
from director_virtual.pipeline import PipelineConfig, regenerate_single_shot, run_staged_pipeline
from director_virtual.schemas import DirectionStyle, DirectorPreferences, ShotStatus
from director_virtual.store import ProjectStore

app = typer.Typer(
    name="director-virtual",
    help="Transforma narracion literaria en desglose cinematografico de tomas y prompts de video.",
    no_args_is_help=True,
)
project_app = typer.Typer(help="Gestion de proyectos persistentes en SQLite.", no_args_is_help=True)
shot_app = typer.Typer(help="Control creativo de tomas (estado, bloqueo, regeneracion).", no_args_is_help=True)
llama_app = typer.Typer(help="Control integrado de llama-server local (perfiles, inicio, estado).", no_args_is_help=True)
wan2gp_app = typer.Typer(help="Integracion local con Wan2GP (verificacion, ejecucion headless y trabajos).", no_args_is_help=True)
app.add_typer(project_app, name="project")
app.add_typer(shot_app, name="shot")
app.add_typer(llama_app, name="llama")
app.add_typer(wan2gp_app, name="wan2gp")
console = Console()

DEFAULT_DB = Path("director_virtual.db")


def _build_provider(
    *,
    provider_name: str,
    url: str,
    model: str,
    yes_send_external: bool,
    data_summary: str,
) -> LLMProvider:
    if provider_name == "llamacpp":
        return LlamaCppProvider(base_url=url, model=model)
    if provider_name == "gemini":
        if not yes_send_external:
            console.print(
                f"[yellow]Aviso de privacidad (PRD seccion 15):[/yellow] "
                f"Se enviara a Google Gemini ({model}, store=False): {data_summary}"
            )
            if not typer.confirm("Confirmas el envio externo de estos datos?"):
                raise typer.Exit(code=0)
        return GeminiProvider(model=model)
    console.print(f"[red]Proveedor no soportado:[/red] {provider_name} (usa 'llamacpp' o 'gemini').")
    raise typer.Exit(code=2)


@app.command("check-server")
def check_server(
    url: str = typer.Option("http://127.0.0.1:8080", "--url", help="URL base de llama-server."),
) -> None:
    """Verifica conectividad y modelo activo en llama-server local."""
    provider = LlamaCppProvider(base_url=url)
    try:
        info = provider.health_check()
    except Exception as exc:
        console.print(f"[red]No se pudo conectar a {url}:[/red] {exc}")
        raise typer.Exit(code=1)

    console.print(f"[green]Servidor activo en {info['base_url']}[/green] (HTTP {info['status_code']})")
    console.print_json(data=info)


@app.command("run")
def run_text(
    text: Optional[str] = typer.Option(None, "--text", "-t", help="Fragmento literario directo."),
    input_file: Optional[Path] = typer.Option(None, "--file", "-f", help="Archivo .txt con la narracion."),
    output: Path = typer.Option(Path("out/result.json"), "--output", "-o", help="Ruta de salida JSON."),
    work_dir: Optional[Path] = typer.Option(None, "--work-dir", help="Carpeta para cache/reanudacion por etapa."),
    provider_name: str = typer.Option("llamacpp", "--provider", "-p", help="Proveedor LLM: llamacpp | gemini."),
    url: str = typer.Option("http://127.0.0.1:8080", "--url", help="URL base de llama-server."),
    model: str = typer.Option("local-model", "--model", "-m", help="Modelo (p. ej. local-model o gemini-3.8-flash)."),
    clip_limit: float = typer.Option(10.0, "--clip-limit", help="Duracion maxima por clip en segundos."),
    prompt_lang: str = typer.Option("en", "--prompt-lang", help="Idioma del video_prompt (en/es)."),
    temperature: float = typer.Option(0.3, "--temp", help="Temperatura de muestreo."),
    seed: int = typer.Option(42, "--seed", help="Semilla para reproducibilidad."),
    deterministic_prompt: bool = typer.Option(
        False,
        "--deterministic-prompt",
        help="Compilar video_prompt por plantilla determinista sin llamada LLM extra en etapa 6.",
    ),
    yes_send_external: bool = typer.Option(
        False,
        "--yes-send-external",
        help="Confirmar explicitamente el envio de datos a un proveedor externo (p. ej. gemini).",
    ),
) -> None:
    """Ejecuta el pipeline completo por etapas sobre un fragmento literario (modo sin proyecto)."""
    if not text and not input_file:
        console.print("[red]Debes indicar --text o --file.[/red]")
        raise typer.Exit(code=2)

    source = text if text else input_file.read_text(encoding="utf-8")
    resolved_model = "gemini-3.8-flash" if (provider_name == "gemini" and model == "local-model") else model
    provider = _build_provider(
        provider_name=provider_name,
        url=url,
        model=resolved_model,
        yes_send_external=yes_send_external,
        data_summary=f"fragmento literario ({len(source)} caracteres)",
    )
    cfg = PipelineConfig(
        clip_duration_limit=clip_limit,
        prompt_language=prompt_lang,
        temperature=temperature,
        seed=seed,
        use_llm_prompt_compiler=not deterministic_prompt,
    )

    result = run_staged_pipeline(source, provider, config=cfg, work_dir=work_dir)

    output.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "bibles": [b.model_dump() for b in result.bibles],
        "beats": [b.model_dump() for b in result.beats],
        "validation": {
            bid: {
                "is_valid": rep.is_valid,
                "errors": [e.__dict__ for e in rep.errors],
                "warnings": [w.__dict__ for w in rep.warnings],
            }
            for bid, rep in result.validations.items()
        },
        "metrics": [m.__dict__ for m in result.metrics],
    }
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    table = Table(title="Resumen de desglose")
    table.add_column("Beat")
    table.add_column("Tomas", justify="right")
    table.add_column("Errores", justify="right")
    table.add_column("Avisos", justify="right")
    for b in result.beats:
        rep = result.validations[b.beat_id]
        table.add_row(b.beat_id, str(len(b.shots)), str(len(rep.errors)), str(len(rep.warnings)))
    console.print(table)
    console.print(f"[green]Guardado en:[/green] {output}")


@app.command("eval-run")
def eval_run(
    model_label: str = typer.Option(..., "--label", "-l", help="Etiqueta del modelo evaluado."),
    passages: Path = typer.Option(Path("eval/passages.json"), "--passages", help="Archivo JSON con pasajes."),
    out_dir: Path = typer.Option(Path("eval/results"), "--out-dir", help="Carpeta de salida."),
    only: Optional[str] = typer.Option(None, "--only", help="IDs separados por coma (p. ej. P01,P02)."),
    provider_name: str = typer.Option("llamacpp", "--provider", "-p", help="Proveedor LLM: llamacpp | gemini."),
    model: Optional[str] = typer.Option(None, "--model", "-m", help="ID exacto de modelo."),
    url: str = typer.Option("http://127.0.0.1:8080", "--url", help="URL base de llama-server."),
    clip_limit: float = typer.Option(10.0, "--clip-limit", help="Duracion maxima por clip en segundos."),
    prompt_lang: str = typer.Option("en", "--prompt-lang", help="Idioma del video_prompt."),
    temperature: float = typer.Option(0.3, "--temp", help="Temperatura."),
    seed: int = typer.Option(42, "--seed", help="Semilla."),
    deterministic_prompt: bool = typer.Option(False, "--deterministic-prompt", help="Compilar prompts sin etapa 6 LLM."),
    yes_send_external: bool = typer.Option(False, "--yes-send-external", help="Confirmar envio externo."),
) -> None:
    """Ejecuta el harness de evaluacion de Fase 0 sobre el set de pasajes."""
    only_ids = [x.strip() for x in only.split(",") if x.strip()] if only else None
    resolved_model = model or model_label
    provider = _build_provider(
        provider_name=provider_name,
        url=url,
        model=resolved_model,
        yes_send_external=yes_send_external,
        data_summary=f"pasajes de prueba ({only or 'todos'}) desde {passages}",
    )
    cfg = PipelineConfig(
        clip_duration_limit=clip_limit,
        prompt_language=prompt_lang,
        temperature=temperature,
        seed=seed,
        use_llm_prompt_compiler=not deterministic_prompt,
    )
    report_path = run_evaluation(
        passages_path=passages,
        provider=provider,
        model_label=model_label,
        output_dir=out_dir,
        config=cfg,
        only_ids=only_ids,
    )
    console.print(f"[green]Evaluacion completada. Informe en:[/green] {report_path}")


# ---------------------------------------------------------------------------
# Comandos de proyecto (SQLite - Fase 1)
# ---------------------------------------------------------------------------


@project_app.command("create")
def project_create(
    name: str = typer.Option(..., "--name", "-n", help="Nombre del proyecto."),
    text: Optional[str] = typer.Option(None, "--text", "-t", help="Narracion literaria."),
    input_file: Optional[Path] = typer.Option(None, "--file", "-f", help="Archivo .txt con la narracion."),
    aspect_ratio: str = typer.Option("16:9", "--aspect", help="Relacion de aspecto."),
    visual_tone: str = typer.Option("", "--tone", help="Tono visual opcional."),
    era: str = typer.Option("", "--era", help="Epoca opcional."),
    prompt_lang: str = typer.Option("en", "--prompt-lang", help="Idioma de video_prompt (en/es)."),
    clip_limit: float = typer.Option(10.0, "--clip-limit", help="Duracion maxima por clip (s)."),
    db: Path = typer.Option(DEFAULT_DB, "--db", help="Ruta a la base SQLite."),
) -> None:
    """Crea un proyecto nuevo en SQLite."""
    if not text and not input_file:
        console.print("[red]Debes indicar --text o --file.[/red]")
        raise typer.Exit(code=2)
    source = text if text else input_file.read_text(encoding="utf-8")
    store = ProjectStore(db)
    proj = store.create_project(
        name=name,
        source_text=source,
        aspect_ratio=aspect_ratio,
        visual_tone=visual_tone,
        era=era,
        prompt_language=prompt_lang,
        clip_duration_limit=clip_limit,
    )
    console.print(f"[green]Proyecto creado:[/green] {proj.project_id} ({proj.name})")


@project_app.command("list")
def project_list(db: Path = typer.Option(DEFAULT_DB, "--db", help="Ruta a la base SQLite.")) -> None:
    """Lista los proyectos guardados."""
    store = ProjectStore(db)
    projects = store.list_projects()
    table = Table(title="Proyectos")
    table.add_column("ID")
    table.add_column("Nombre")
    table.add_column("Aspect")
    table.add_column("Clip max (s)", justify="right")
    table.add_column("Actualizado")
    for p in projects:
        table.add_row(p.project_id, p.name, p.aspect_ratio, str(p.clip_duration_limit), p.updated_at[:19])
    console.print(table)


@project_app.command("update-text")
def project_update_text(
    project_id: str = typer.Argument(..., help="ID del proyecto."),
    text: Optional[str] = typer.Option(None, "--text", "-t", help="Nuevo texto fuente."),
    input_file: Optional[Path] = typer.Option(None, "--file", "-f", help="Archivo .txt con el nuevo texto."),
    db: Path = typer.Option(DEFAULT_DB, "--db", help="Ruta a la base SQLite."),
) -> None:
    """Edita el texto fuente y marca como `stale` las tomas afectadas sin borrarlas (AC-14)."""
    if not text and not input_file:
        console.print("[red]Debes indicar --text o --file.[/red]")
        raise typer.Exit(code=2)
    new_text = text if text else input_file.read_text(encoding="utf-8")
    store = ProjectStore(db)
    stale_ids = store.update_source_text(project_id, new_text)
    console.print(f"[green]Texto actualizado.[/green] Tomas marcadas como stale ({len(stale_ids)}): {stale_ids}")


@project_app.command("direct")
def project_direct(
    project_id: str = typer.Argument(..., help="ID del proyecto."),
    provider_name: str = typer.Option("llamacpp", "--provider", "-p", help="Proveedor LLM: llamacpp | gemini."),
    url: str = typer.Option("http://127.0.0.1:8080", "--url", help="URL base de llama-server."),
    model: str = typer.Option("local-model", "--model", "-m", help="Modelo."),
    temperature: float = typer.Option(0.3, "--temp", help="Temperatura."),
    seed: int = typer.Option(42, "--seed", help="Semilla."),
    yes_send_external: bool = typer.Option(False, "--yes-send-external", help="Confirmar envio externo."),
    db: Path = typer.Option(DEFAULT_DB, "--db", help="Ruta a la base SQLite."),
) -> None:
    """Genera o regenera la secuencia de tomas del proyecto respetando tomas bloqueadas (AC-08)."""
    store = ProjectStore(db)
    proj = store.get_project(project_id)
    resolved_model = "gemini-3.8-flash" if (provider_name == "gemini" and model == "local-model") else model
    provider = _build_provider(
        provider_name=provider_name,
        url=url,
        model=resolved_model,
        yes_send_external=yes_send_external,
        data_summary=f"proyecto '{proj.name}' ({len(proj.source_text)} caracteres)",
    )
    cfg = PipelineConfig(
        project_id=proj.project_id,
        clip_duration_min=proj.clip_duration_min,
        clip_duration_limit=proj.clip_duration_limit,
        target_total_duration=proj.target_duration_seconds,
        prompt_language=proj.prompt_language,
        temperature=temperature,
        seed=seed,
    )
    res = run_staged_pipeline(proj.source_text, provider, config=cfg)

    for bible in res.bibles:
        store.save_bible(proj.project_id, bible)
    total_shots = 0
    for beat in res.beats:
        saved = store.save_beat_result(proj.project_id, beat)
        total_shots += len(saved)

    console.print(f"[green]Direccion guardada en SQLite:[/green] {len(res.beats)} beat(s), {total_shots} toma(s).")


@project_app.command("export")
def project_export(
    project_id: str = typer.Argument(..., help="ID del proyecto."),
    fmt: str = typer.Option("json", "--format", "-f", help="Formato: json | md | csv."),
    output: Path = typer.Option(..., "--output", "-o", help="Archivo de salida."),
    db: Path = typer.Option(DEFAULT_DB, "--db", help="Ruta a la base SQLite."),
) -> None:
    """Exporta un proyecto a JSON validado, Markdown o CSV (AC-09)."""
    store = ProjectStore(db)
    proj = store.get_project(project_id)
    bibles = store.get_latest_bibles(project_id)
    beats = store.get_beats_with_shots(project_id)

    fmt_norm = fmt.lower()
    if fmt_norm == "json":
        content = export_project_json(proj, bibles, beats)
    elif fmt_norm in ("md", "markdown"):
        content = export_project_markdown(proj, bibles, beats)
    elif fmt_norm == "csv":
        content = export_project_csv(beats)
    else:
        console.print("[red]Formato invalido. Usa json, md o csv.[/red]")
        raise typer.Exit(code=2)

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(content, encoding="utf-8")
    console.print(f"[green]Exportado ({fmt_norm}):[/green] {output}")


@project_app.command("export-wan2gp")
def project_export_wan2gp(
    project_id: str = typer.Argument(..., help="ID del proyecto."),
    output: Path = typer.Option(Path("out/wan2gp_queue.json"), "--output", "-o", help="Archivo queue.json de salida."),
    mode: str = typer.Option("ref2va", "--mode", help="ref2va | t2v | continue_last_video"),
    resolution: str = typer.Option("832x480", "--resolution", help="Resolucion de video (default 480p: 832x480)."),
    include_assets: bool = typer.Option(True, "--assets/--no-assets", help="Incluir fichas de assets con Flux 2 Klein 9B."),
    include_first_frames: bool = typer.Option(False, "--first-frames/--no-first-frames", help="Incluir first frames con Flux 2 Klein 9B."),
    continue_subsequent: bool = typer.Option(False, "--continue-subsequent", help="Usar modo continuar ultimo video desde la toma 2."),
    allow_dialogue: bool = typer.Option(False, "--allow-dialogue/--no-dialogue", help="Permitir dialogos hablados (por defecto: no)."),
    allow_music: bool = typer.Option(False, "--allow-music/--no-music", help="Permitir musica en el clip (por defecto: solo ambiente)."),
    db: Path = typer.Option(DEFAULT_DB, "--db", help="Ruta a la base SQLite."),
) -> None:
    """Exporta cola JSON nativa de Wan2GP (480p H3 Singularity V2 + Lightx2v Fusion 8 Steps, sin enhancer Qwen)."""
    from director_virtual.wan2gp_compiler import export_wan2gp_queue_json

    store = ProjectStore(db)
    proj = store.get_project(project_id)
    bibles = store.get_latest_bibles(project_id)
    beats = store.get_beats_with_shots(project_id)
    content = export_wan2gp_queue_json(
        proj,
        bibles,
        beats,
        mode=mode,  # type: ignore[arg-type]
        resolution=resolution,
        include_asset_jobs=include_assets,
        include_first_frame_jobs=include_first_frames,
        continue_subsequent_shots=continue_subsequent,
        allow_dialogue=allow_dialogue,
        allow_music=allow_music,
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(content, encoding="utf-8")
    console.print(f"[green]Cola Wan2GP exportada (480p H3 Singularity V2 + Lightx2v Fusion 8 Steps):[/green] {output}")


@project_app.command("backup-export")
def backup_export(
    project_id: str = typer.Argument(..., help="ID del proyecto."),
    output: Path = typer.Option(..., "--output", "-o", help="Archivo JSON de copia de seguridad."),
    db: Path = typer.Option(DEFAULT_DB, "--db", help="Ruta a la base SQLite."),
) -> None:
    """Exporta un proyecto completo (incluyendo historial) en un solo archivo."""
    store = ProjectStore(db)
    data = store.export_backup(project_id)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    console.print(f"[green]Backup guardado en:[/green] {output}")


@project_app.command("backup-import")
def backup_import(
    input_file: Path = typer.Argument(..., help="Archivo JSON de copia de seguridad."),
    overwrite: bool = typer.Option(False, "--overwrite", help="Reemplazar si el proyecto ya existe."),
    db: Path = typer.Option(DEFAULT_DB, "--db", help="Ruta a la base SQLite."),
) -> None:
    """Importa un proyecto completo desde un archivo de copia de seguridad."""
    store = ProjectStore(db)
    data = json.loads(input_file.read_text(encoding="utf-8"))
    pid = store.import_backup(data, overwrite=overwrite)
    console.print(f"[green]Backup importado:[/green] {pid}")


@project_app.command("prefs")
def project_prefs(
    project_id: str = typer.Argument(..., help="ID del proyecto."),
    pacing: Optional[str] = typer.Option(None, "--pacing", help="lento | medio | dinamico"),
    camera_style: Optional[str] = typer.Option(None, "--camera", help="contenido | equilibrado | expresivo"),
    detail_shots: Optional[str] = typer.Option(None, "--details", help="minimos | narrativos | frecuentes"),
    allow_dialogue: Optional[bool] = typer.Option(None, "--allow-dialogue/--no-dialogue", help="Permitir dialogos hablados."),
    allow_music: Optional[bool] = typer.Option(None, "--allow-music/--no-music", help="Permitir musica (por defecto solo ambiente)."),
    notes: Optional[str] = typer.Option(None, "--notes", help="Notas explicitas del usuario."),
    db: Path = typer.Option(DEFAULT_DB, "--db", help="Ruta a la base SQLite."),
) -> None:
    """Muestra o guarda preferencias explicitas del usuario para el proyecto (Seccion 9)."""
    store = ProjectStore(db)
    current = store.get_preferences(project_id)
    updated = DirectorPreferences(
        pacing=pacing or current.pacing,
        camera_style=camera_style or current.camera_style,
        detail_shots=detail_shots or current.detail_shots,
        allow_dialogue=current.allow_dialogue if allow_dialogue is None else allow_dialogue,
        allow_music=current.allow_music if allow_music is None else allow_music,
        custom_notes=notes if notes is not None else current.custom_notes,
    )
    if any(x is not None for x in (pacing, camera_style, detail_shots, allow_dialogue, allow_music, notes)):
        store.save_preferences(project_id, updated)
        console.print("[green]Preferencias explicitas guardadas.[/green]")
    console.print_json(data=updated.model_dump())


@project_app.command("propose")
def project_propose(
    project_id: str = typer.Argument(..., help="ID del proyecto."),
    style: DirectionStyle = typer.Option(DirectionStyle.CONTEMPLATIVO, "--style", "-s", help="clasico | contemplativo | dinamico | subjetivo"),
    label: str = typer.Option("", "--label", "-l", help="Etiqueta opcional."),
    provider_name: str = typer.Option("llamacpp", "--provider", "-p", help="Proveedor LLM: llamacpp | gemini."),
    url: str = typer.Option("http://127.0.0.1:8080", "--url", help="URL base de llama-server."),
    model: str = typer.Option("local-model", "--model", "-m", help="Modelo."),
    yes_send_external: bool = typer.Option(False, "--yes-send-external", help="Confirmar envio externo."),
    db: Path = typer.Option(DEFAULT_DB, "--db", help="Ruta a la base SQLite."),
) -> None:
    """Genera una propuesta global alternativa sin sobrescribir la continuidad principal."""
    store = ProjectStore(db)
    proj = store.get_project(project_id)
    resolved_model = "gemini-3.8-flash" if (provider_name == "gemini" and model == "local-model") else model
    provider = _build_provider(
        provider_name=provider_name,
        url=url,
        model=resolved_model,
        yes_send_external=yes_send_external,
        data_summary=f"propuesta alternativa ({style.value}) del proyecto '{proj.name}'",
    )
    cfg = PipelineConfig(
        project_id=proj.project_id,
        clip_duration_min=proj.clip_duration_min,
        clip_duration_limit=proj.clip_duration_limit,
        target_total_duration=proj.target_duration_seconds,
        prompt_language=proj.prompt_language,
        direction_style=style.value,
        preferences=proj.preferences(),
        temperature=0.45,
        seed=None,
    )
    res = run_staged_pipeline(proj.source_text, provider, config=cfg)
    prop = store.save_proposal(
        project_id,
        style=style.value,
        label=label or f"Alternativa ({style.value})",
        bibles=res.bibles,
        beats=res.beats,
        is_active=False,
    )
    console.print(f"[green]Propuesta alternativa guardada:[/green] {prop.proposal_id} ({prop.label})")


@project_app.command("proposals")
def project_proposals(
    project_id: str = typer.Argument(..., help="ID del proyecto."),
    db: Path = typer.Option(DEFAULT_DB, "--db", help="Ruta a la base SQLite."),
) -> None:
    """Lista todas las propuestas globales guardadas para un proyecto."""
    store = ProjectStore(db)
    props = store.list_proposals(project_id)
    table = Table(title=f"Propuestas de {project_id}")
    table.add_column("ID")
    table.add_column("Estilo")
    table.add_column("Etiqueta")
    table.add_column("Activa")
    table.add_column("Tomas", justify="right")
    for pr in props:
        n_shots = sum(len(b.shots) for b in pr.beats)
        table.add_row(pr.proposal_id, pr.style, pr.label, "SI" if pr.is_active else "-", str(n_shots))
    console.print(table)


@project_app.command("activate-proposal")
def project_activate_proposal(
    project_id: str = typer.Argument(..., help="ID del proyecto."),
    proposal_id: str = typer.Argument(..., help="ID de la propuesta a activar."),
    db: Path = typer.Option(DEFAULT_DB, "--db", help="Ruta a la base SQLite."),
) -> None:
    """Promueve una propuesta alternativa como principal (respetando tomas locked)."""
    store = ProjectStore(db)
    shots = store.activate_proposal(project_id, proposal_id)
    console.print(f"[green]Propuesta {proposal_id} activada.[/green] Tomas actuales: {len(shots)}")


@project_app.command("check")
def project_check(
    project_id: str = typer.Argument(..., help="ID del proyecto."),
    db: Path = typer.Option(DEFAULT_DB, "--db", help="Ruta a la base SQLite."),
) -> None:
    """Ejecuta validacion determinista y chequeos de raccord sobre el proyecto (Fase 3)."""
    from director_virtual.validator import validate_beat_output

    store = ProjectStore(db)
    proj = store.get_project(project_id)
    bibles = {b.scene_id: b for b in store.get_latest_bibles(project_id)}
    beats = store.get_beats_with_shots(project_id)

    table = Table(title=f"Validacion y Raccord — {proj.name}")
    table.add_column("Beat")
    table.add_column("Toma")
    table.add_column("Severidad")
    table.add_column("Codigo")
    table.add_column("Mensaje")

    total_issues = 0
    for beat in beats:
        bible = bibles.get(beat.scene_id)
        if not bible:
            continue
        rep = validate_beat_output(
            beat,
            bible,
            clip_duration_min=proj.clip_duration_min,
            clip_duration_limit=proj.clip_duration_limit,
            target_total_duration=proj.target_duration_seconds,
        )
        for iss in rep.issues:
            total_issues += 1
            color = "red" if iss.severity == "error" else "yellow"
            table.add_row(beat.beat_id, iss.shot_id or "-", f"[{color}]{iss.severity}[/{color}]", iss.code, iss.message)

    if total_issues == 0:
        console.print("[green]Sin errores ni avisos de raccord.[/green]")
    else:
        console.print(table)


# ---------------------------------------------------------------------------
# Comandos de toma individual (AC-07, AC-08)
# ---------------------------------------------------------------------------


@shot_app.command("set-status")
def shot_set_status(
    project_id: str = typer.Argument(..., help="ID del proyecto."),
    shot_id: str = typer.Argument(..., help="ID de la toma (p. ej. S01-SH001)."),
    status: ShotStatus = typer.Argument(..., help="proposed | approved | locked | stale | rejected."),
    db: Path = typer.Option(DEFAULT_DB, "--db", help="Ruta a la base SQLite."),
) -> None:
    """Cambia el estado de una toma (aprobar, bloquear, rechazar)."""
    store = ProjectStore(db)
    sh = store.set_shot_status(project_id, shot_id, status)
    console.print(f"[green]{sh.shot_id}[/green] -> estado `{sh.status.value}` (v{sh.version})")


@shot_app.command("regen")
def shot_regen(
    project_id: str = typer.Argument(..., help="ID del proyecto."),
    shot_id: str = typer.Argument(..., help="ID de la toma a regenerar."),
    instruction: str = typer.Option(
        "Propone una alternativa distinta manteniendo la continuidad.",
        "--instruction",
        "-i",
        help="Indicacion creativa para la alternativa.",
    ),
    provider_name: str = typer.Option("llamacpp", "--provider", "-p", help="Proveedor LLM: llamacpp | gemini."),
    url: str = typer.Option("http://127.0.0.1:8080", "--url", help="URL base de llama-server."),
    model: str = typer.Option("local-model", "--model", "-m", help="Modelo."),
    yes_send_external: bool = typer.Option(False, "--yes-send-external", help="Confirmar envio externo."),
    db: Path = typer.Option(DEFAULT_DB, "--db", help="Ruta a la base SQLite."),
) -> None:
    """Regenera UNA toma individual manteniendo el resto de la secuencia y la biblia (AC-07)."""
    store = ProjectStore(db)
    proj = store.get_project(project_id)
    shot = store.get_shot(project_id, shot_id)
    if shot.status == ShotStatus.LOCKED:
        console.print(f"[red]La toma {shot_id} esta bloqueada (locked). Desbloqueala primero.[/red]")
        raise typer.Exit(code=1)

    beats = {b.beat_id: b for b in store.get_beats_with_shots(project_id)}
    beat = beats[shot.beat_id]
    bibles = {b.scene_id: b for b in store.get_latest_bibles(project_id)}
    bible = bibles[shot.scene_id]

    resolved_model = "gemini-3.8-flash" if (provider_name == "gemini" and model == "local-model") else model
    provider = _build_provider(
        provider_name=provider_name,
        url=url,
        model=resolved_model,
        yes_send_external=yes_send_external,
        data_summary=f"toma {shot_id} del proyecto '{proj.name}'",
    )
    cfg = PipelineConfig(
        project_id=proj.project_id,
        clip_duration_min=proj.clip_duration_min,
        clip_duration_limit=proj.clip_duration_limit,
        prompt_language=proj.prompt_language,
    )
    new_shot, _ = regenerate_single_shot(
        shot=shot,
        beat_text=beat.source_text,
        dramatic_intent=beat.dramatic_intent,
        bible=bible,
        provider=provider,
        instruction=instruction,
        config=cfg,
    )
    saved = store.save_new_shot_version(project_id, new_shot)
    console.print(f"[green]Nueva version guardada:[/green] {saved.shot_id} v{saved.version}")


@shot_app.command("history")
def shot_history_cmd(
    project_id: str = typer.Argument(..., help="ID del proyecto."),
    shot_id: str = typer.Argument(..., help="ID de la toma."),
    db: Path = typer.Option(DEFAULT_DB, "--db", help="Ruta a la base SQLite."),
) -> None:
    """Muestra el historial de versiones de una toma."""
    store = ProjectStore(db)
    hist = store.get_shot_history(project_id, shot_id)
    table = Table(title=f"Historial {shot_id}")
    table.add_column("Version")
    table.add_column("Estado")
    table.add_column("Camara")
    table.add_column("Prompt (inicio)")
    for s in hist:
        table.add_row(f"v{s.version}", s.status.value, s.camera_movement.type.value, s.video_prompt.text[:80])
    console.print(table)


@shot_app.command("restore")
def shot_restore_cmd(
    project_id: str = typer.Argument(..., help="ID del proyecto."),
    shot_id: str = typer.Argument(..., help="ID de la toma."),
    version: int = typer.Argument(..., help="Numero de version a restaurar."),
    db: Path = typer.Option(DEFAULT_DB, "--db", help="Ruta a la base SQLite."),
) -> None:
    """Restaura una version anterior de la toma creando una nueva version actual."""
    store = ProjectStore(db)
    saved = store.restore_shot_version(project_id, shot_id, version)
    console.print(f"[green]{saved.shot_id} restaurada desde v{version} -> nueva v{saved.version}[/green]")


def _detect_lan_ip() -> str | None:
    """Detecta la IP LAN local sin enviar trafico externo."""
    import socket

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except Exception:
        return None


@app.command("serve")
def serve(
    host: str = typer.Option("127.0.0.1", "--host", help="Host de escucha (usa 0.0.0.0 o --lan para acceso en red local)."),
    port: int = typer.Option(8765, "--port", help="Puerto local."),
    lan: bool = typer.Option(False, "--lan", help="Escuchar en 0.0.0.0 para acceder desde celular/tablet en la LAN."),
    db: Path = typer.Option(DEFAULT_DB, "--db", help="Ruta a la base SQLite."),
) -> None:
    """Inicia la interfaz web (local o LAN, compatible con mobile)."""
    import uvicorn

    from director_virtual.web import create_app

    bind_host = "0.0.0.0" if lan else host
    console.print(f"[green]Director Virtual UI (local):[/green] http://127.0.0.1:{port}")
    if bind_host == "0.0.0.0":
        lan_ip = _detect_lan_ip()
        if lan_ip:
            console.print(f"[cyan]Acceso en red local (LAN / celular):[/cyan] http://{lan_ip}:{port}")
        else:
            console.print(f"[cyan]Escuchando en todas las interfaces (0.0.0.0:{port}).[/cyan]")
        console.print("[dim]Si el celular no conecta, permite el puerto en el Firewall de Windows (red privada).[/dim]")
    uvicorn.run(create_app(db_path=db), host=bind_host, port=port, log_level="info")


# ---------------------------------------------------------------------------
# Comandos integrados de llama-server local
# ---------------------------------------------------------------------------


@llama_app.command("profiles")
def llama_profiles_cmd(
    profiles_path: Path = typer.Option(DEFAULT_PROFILES_PATH, "--profiles", help="Ruta a profiles.json."),
) -> None:
    """Lista los perfiles de modelos disponibles en profiles.json."""
    mgr = LlamaServerManager(profiles_path=profiles_path)
    profiles = mgr.list_profiles()
    table = Table(title=f"Perfiles llama.cpp ({profiles_path})")
    table.add_column("ID")
    table.add_column("Modelo")
    table.add_column("tok/s", justify="right")
    table.add_column("Nota")
    for p in profiles:
        table.add_row(p.id, p.label, str(p.speed or "-"), p.note)
    console.print(table)


@llama_app.command("status")
def llama_status_cmd(
    port: int = typer.Option(8080, "--port", help="Puerto de llama-server."),
) -> None:
    """Comprueba si hay un llama-server respondiendo en el puerto indicado."""
    mgr = LlamaServerManager()
    console.print_json(data=mgr.status(port=port))


@llama_app.command("start")
def llama_start_cmd(
    profile_id: str = typer.Argument(..., help="ID del perfil (p. ej. gemma4-26b o q38-9b)."),
    port: int = typer.Option(8080, "--port", help="Puerto local."),
    ctx: int = typer.Option(16384, "--ctx", help="Tamano de contexto."),
    reasoning_off: bool = typer.Option(True, "--reasoning-off/--allow-reasoning", help="Desactivar tokens de pensamiento."),
    profiles_path: Path = typer.Option(DEFAULT_PROFILES_PATH, "--profiles", help="Ruta a profiles.json."),
    exe_path: Path = typer.Option(DEFAULT_LLAMA_EXE, "--exe", help="Ruta a llama-server.exe."),
) -> None:
    """Lanza llama-server en primer plano hasta Ctrl+C usando un perfil de profiles.json."""
    mgr = LlamaServerManager(profiles_path=profiles_path, default_exe=exe_path)
    console.print(f"[cyan]Iniciando llama-server ({profile_id}) en http://127.0.0.1:{port}...[/cyan]")
    st = mgr.start(profile_id, port=port, ctx_override=ctx, reasoning_off=reasoning_off, wait_ready_seconds=60.0)
    if st["state"] != "running":
        console.print(f"[red]No quedo listo (estado: {st['state']}).[/red]")
        for line in st.get("log_tail", []):
            console.print(line)
        mgr.stop()
        raise typer.Exit(code=1)
    console.print(f"[green]llama-server activo (PID {st['pid']}). Pulsa Ctrl+C para detener y liberar VRAM.[/green]")
    try:
        while True:
            import time

            time.sleep(1.0)
    except KeyboardInterrupt:
        console.print("\n[yellow]Deteniendo llama-server...[/yellow]")
        mgr.stop()
        console.print("[green]Detenido.[/green]")


# ---------------------------------------------------------------------------
# Comandos de integracion Wan2GP (Fase 5)
# ---------------------------------------------------------------------------


@wan2gp_app.command("check")
def wan2gp_check_cmd() -> None:
    """Verifica la instalacion local de Wan2GP (wgp.py y env_uv)."""
    from director_virtual.wan2gp_adapter import Wan2GPAdapter

    adapter = Wan2GPAdapter()
    console.print_json(data=adapter.check_installation())


@wan2gp_app.command("jobs")
def wan2gp_jobs_cmd(
    project_id: str = typer.Argument(..., help="ID del proyecto."),
    db: Path = typer.Option(DEFAULT_DB, "--db", help="Ruta a la base SQLite."),
) -> None:
    """Lista trabajos de Wan2GP vinculados a un proyecto."""
    store = ProjectStore(db)
    rows = store.list_wan2gp_jobs(project_id)
    table = Table(title=f"Trabajos Wan2GP — {project_id}")
    table.add_column("Job ID")
    table.add_column("Toma")
    table.add_column("Modo")
    table.add_column("Dry-Run")
    table.add_column("Estado")
    table.add_column("Archivos", justify="right")
    for r in rows:
        table.add_row(
            r["job_id"],
            f"{r['shot_id']} (v{r['shot_version']})" if r["shot_version"] else r["shot_id"],
            f"{r['mode']} {r['resolution']}",
            "SI" if r["dry_run"] else "-",
            r["status"],
            str(len(r["result_files"])),
        )
    console.print(table)


@wan2gp_app.command("run")
def wan2gp_run_cmd(
    project_id: str = typer.Argument(..., help="ID del proyecto."),
    shot_id: Optional[str] = typer.Option(None, "--shot", help="Generar solo una toma especifica (p. ej. S01-SH001)."),
    mode: str = typer.Option("ref2va", "--mode", help="ref2va | t2v | continue_last_video"),
    resolution: str = typer.Option("832x480", "--resolution", help="Resolucion 480p por defecto."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Solo validar la cola en Wan2GP sin generar."),
    release_gpu: bool = typer.Option(True, "--release-gpu/--keep-llm", help="Detener llama-server antes de lanzar Wan2GP."),
    db: Path = typer.Option(DEFAULT_DB, "--db", help="Ruta a la base SQLite."),
) -> None:
    """Ejecuta la cola en Wan2GP headless (`wgp.py --process`) con turnos de GPU."""
    import uuid

    from director_virtual.wan2gp_adapter import Wan2GPAdapter
    from director_virtual.wan2gp_compiler import build_wan2gp_queue

    store = ProjectStore(db)
    proj = store.get_project(project_id)
    bibles = store.get_latest_bibles(project_id)
    beats = store.get_beats_with_shots(project_id)
    shot_ver = None
    if shot_id:
        filtered = []
        for b in beats:
            matched = [s for s in b.shots if s.shot_id == shot_id]
            if matched:
                shot_ver = matched[0].version
                cb = b.model_copy(deep=True)
                cb.shots = matched
                filtered.append(cb)
        if not filtered:
            console.print(f"[red]Toma no encontrada: {shot_id}[/red]")
            raise typer.Exit(code=1)
        beats = filtered

    tasks = build_wan2gp_queue(
        proj,
        bibles,
        beats,
        mode=mode,  # type: ignore[arg-type]
        resolution=resolution,
        include_asset_jobs=not bool(shot_id),
    )
    run_id = f"wgp-{uuid.uuid4().hex[:8]}"
    proj_out = Path("out") / project_id
    queue_zip = proj_out / "jobs" / f"{run_id}_queue.zip"
    out_dir = proj_out / "videos"
    log_path = proj_out / "jobs" / f"{run_id}.log"

    store.create_wan2gp_job(
        job_id=run_id,
        project_id=project_id,
        shot_id=shot_id or "ALL",
        shot_version=shot_ver,
        mode=mode,
        resolution=resolution,
        dry_run=dry_run,
        queue_zip_path=str(queue_zip),
        output_dir=str(out_dir),
        log_path=str(log_path),
    )
    adapter = Wan2GPAdapter()
    mgr = LlamaServerManager()
    try:
        res = adapter.run_queue(
            tasks=tasks,
            queue_zip=queue_zip,
            output_dir=out_dir,
            log_path=log_path,
            dry_run=dry_run,
            release_llm_gpu=release_gpu,
            llama_manager=mgr,
            on_progress=lambda ev: console.print(f"[cyan]{ev['message']}[/cyan]"),
        )
        store.update_wan2gp_job(run_id, status="completed", result_files=res["result_files"])
        console.print(f"[green]Wan2GP completado ({run_id}):[/green] {len(res['result_files'])} archivo(s) en {out_dir}")
    except Exception as exc:
        store.update_wan2gp_job(run_id, status="error", error_message=str(exc))
        console.print(f"[red]Error Wan2GP:[/red] {exc}")
        raise typer.Exit(code=1)
