# Arquitectura — Director Virtual (v0.7.0)

## Diagrama de flujo de datos

```mermaid
flowchart LR
  Input["Narracion literaria (CLI o Studio UI LAN)"] --> S1["Etapa 1: Segmentacion"]
  S1 --> S2["Etapa 2: Analisis (Paso A) + Biblia"]
  S2 --> S3["Etapa 3: Plan de cobertura (Paso B)"]
  S3 --> S4["Etapa 4: Detalle por toma + Geometría"]
  S4 --> S5["Etapa 5: Validacion determinista + Raccord"]
  S5 --> S6["Etapa 6: Compilacion de prompt (EN)"]
  S6 --> Store["ProjectStore (SQLite)"]
  Store --> Comp["Wan2GP Compiler (Flux 3 Klein + MiniMax H3)"]
  Comp --> WGP["Wan2GPAdapter (wgp.py --process queue.zip)"]
  Store --> Exp["Exporter (JSON / Markdown / CSV / queue.zip)"]
  Store --> UI["FastAPI Studio UI (4 solapas + Lightbox + Dock)"]
  UI --> Llama["LlamaServerManager (llama-server.exe + Win Job Object)"]
  WGP -. "Turno GPU: detiene llama-server" .-> Llama
```

## Modulos (`src/director_virtual/`)

| Modulo | Responsabilidad | Estado |
|---|---|---|
| `schemas.py` | Contratos Pydantic v2 (`schema_version = "1.0"`), entidades de biblia con `retention_mode`, `generation_mode`, `soundscape`, `first_frame_status`, `video_status` y referencias visuales. | Implementado |
| `llm_provider.py` | Interfaz desacoplada `LLMProvider`, `LlamaCppProvider` (`response_format.json_schema` `strict: true`) y `GeminiProvider` opcional (`google-genai`, `store=False`). | Implementado |
| `llama_manager.py` | Gestor integrado de `llama-server.exe` leyendo `profiles.json` + **Windows Job Object (`KILL_ON_JOB_CLOSE`)** para garantizar el cierre automatico al cerrar el `.bat`. | Implementado |
| `pipeline.py` | Pipeline en 6 etapas con persistencia/reanudacion por etapa, progreso en vivo, cancelacion cooperativa (`JobCancelledError`), auto-sanitizacion de IDs de biblia y `regenerate_single_shot`. | Implementado |
| `validator.py` | Validaciones deterministas (duracion min/max, division automatica de clips largos en `continue_last_video`, `camera_movement != subject_movement`, `source_span`, fugas de IDs y chequeos de raccord). | Implementado |
| `store.py` | Persistencia local en `sqlite3`: proyectos, biblias versionadas, historial de versiones de tomas, `locked`, `stale`, propuestas alternativas, tabla `wan2gp_jobs` y backup/restore en 1 archivo. | Implementado |
| `wan2gp_compiler.py` | Compilador nativo **MiniMax H3** (100% EN, 6 secciones Ref2VA / 4 secciones T2V / `continue_last_video`, selector 33B / Pruned 20B / PDD 20B, validador `H3 Check`, U2NET off) y **Flux 3 Klein 5.6B** (`video_prompt_type="I"`, `<ref_image_0>` para variantes y First Frames). | Implementado |
| `wan2gp_adapter.py` | Adaptador headless contra `X:\Wan2GP` (`wgp.py --process <queue.zip> --output-dir <dir> [--dry-run]`), empaquetado autocontenido de `queue.zip` con imagenes, turnos de GPU, cancelacion y Windows Job Object. | Implementado |
| `exporter.py` | Exportacion a JSON validado, Markdown legible y CSV. | Implementado |
| `eval_harness.py` | Harness de evaluacion con 8 pasajes (`eval/passages.json`) y reporte para rubrica. | Implementado |
| `cli.py` | Interfaz de linea de comandos Typer (`check-server`, `run`, `eval-run`, `project *`, `shot *`, `llama *`, `wan2gp *`, `serve [--lan]`). | Implementado |
| `web.py` + `static/index.html` | Servidor FastAPI + **Studio UI** (tema oscuro Obsidian/Cinema Amber, 4 solapas por paso, beats/tomas colapsables, barra inferior fija con **Detener**, lightbox de imagenes/videos y aprobacion/regeneracion masiva). | Implementado |
