# Changelog

## 0.7.0 — 2026-12-15 (Studio UI, Coherencia H3/Flux 3, Aprobacion de Medios y Estabilidad Windows)

### UI y flujo de trabajo
- Rediseño **Obsidian / Cinema Studio** (tema oscuro por defecto con toggle claro/oscuro, `DESIGN.md`, `Plus Jakarta Sans` + `JetBrains Mono`, header y dock inferior flotantes).
- Pantalla unica organizada en **4 solapas por paso** (*1. Guion y Direccion*, *2. Biblia y Refs*, *3. Tomas y Storyboard*, *4. Produccion Wan2GP*) con beats y tomas colapsables preservando estado abierto y scroll al actualizar.
- **Cancelacion universal (`POST /api/jobs/{job_id}/cancel`)** con boton **Detener** siempre visible en la barra fija inferior para tareas de LLM, Flux 3 Klein y MiniMax H3.
- **Toasts accesibles en top-layer** (`#toastRegion` con `popover="manual"`) siempre visibles sobre el dock inferior en cualquier posicion de scroll.
- **Lightbox nativo (`<dialog>`)** para ampliar cualquier imagen de referencia / First Frame y reproducir/ampliar videos `.mp4` directamente en cada toma y galeria (`/api/media` con MIME explicito).
- **Aprobacion/desaprobacion de First Frames y Videos** (`first_frame_status`, `video_status`) + botones **Regenerar FF no aprobados**, **Regenerar videos no aprobados**, **Regenerar todos los prompts H3** y autoguardado de ediciones antes de regenerar.

### Compilador MiniMax H3, Flux 3 Klein 5.6B y estabilidad
- **Selector de modelo MiniMax H3** (`minimax_h3_singularity_v2` 33B, `minimax_h3_singularity_v2_pruned` 20B y `minimax_h3_ref2va_pruned_pdd` 20B 8-step nativo sin LoRA extra), `remove_background_images_ref=0` (sin U2NET), `sliding_window_size=192` en 33B y reanudacion de colas omitiendo videos ya generados.
- **Prompts MiniMax H3 100% en ingles** sin filtrar campos internos en espanol, mas validador `H3 Check`, `retention_mode` por entidad, `soundscape` por toma y coherencia espacial/direccional estricta en Etapa 4, Etapa 6 y First Frames.
- **Flux 3 Klein 5.6B con referencias activas:** `video_prompt_type="I"` y `<ref_image_0>` para variantes de biblia (`CHAR-01_STATE` heredando `CHAR-01`) y First Frames, incluyendo `entity.name` y escala real arquitectonica para estructuras/vehiculos.
- **Carpeta unificada por proyecto** (`out/<project_id>/{refs,first_frames,videos,jobs}`), empaquetado autocontenido **`queue.zip`** (con imagenes embebidas) y cierre automatico de `llama-server.exe` / `wgp.py` al cerrar el `.bat` mediante **Windows Job Object (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`)**.

## 0.6.0 — 2026-12-13 (Fase 6 — Referencias visuales, Storyboard y Flux 3 Klein 5.6B)

### Fase 6 (Referencias visuales)
- Actualizado el modelo de imagen por defecto a **Flux 3 Klein 5.6B** (`flux3_klein`, 16 steps, `guidance_scale=1`, `image_mode=1`, `prompt_enhancer=""`, verificado en `X:\Wan2GP\defaults\flux3_klein.json`), pasando `image_refs` de los assets al generar `first_frame` de tomas nuevas.
- Subida de imagenes desde PC o celular (`/api/projects/{id}/assets/upload`) y vinculacion a `bible.visual_references`, `shot.reference_assets`, `shot.first_frame` y `shot.last_frame`.
- Generacion en un clic de fichas de assets con Flux 3 Klein 5.6B (`/api/projects/{id}/wan2gp/generate-assets`) con auto-vinculacion a cada entidad de la biblia.
- Galeria de referencias visuales y tira de miniaturas de storyboard en cada toma servidas de forma segura via `/api/media` (restringido a `out/`).

## 0.5.0 — 2026-12-13 (Fase 5 — Integracion directa con Wan2GP y turnos de GPU)

### Fase 5 (Wan2GP)
- Adaptador headless (`wan2gp_adapter.py`) verificado contra `X:\Wan2GP` (`env_uv\Scripts\python.exe wgp.py --process <queue.zip> --output-dir <dir> [--dry-run]`).
- Politica de turnos de GPU: detiene automaticamente `llama-server` antes de lanzar Wan2GP para liberar VRAM en la RTX 5070 12 GB.
- Tabla SQLite `wan2gp_jobs` que guarda el vinculo entre `shot_id` (y version), `queue.zip`, directorio de salida, logs y archivos generados.
- Botones **Validar en Wan2GP (Dry-Run)**, **Ejecutar en Wan2GP (libera VRAM)**, **Generar clip (Wan2GP)** por toma individual y **Cancelar Wan2GP activo** en la UI + subcomandos `wan2gp check/run/jobs` en CLI.
- Regla de audio configurable por defecto: `allow_dialogue=False`, `allow_music=False` (solo sonido ambiente/foley, ideal videoclip musical).
- Documentacion de Fase 5: `docs/WAN2GP_INTEGRATION.md`.

## 0.4.0 — 2026-12-13 (Fase 4 — Compilador MiniMax H3 + Flux Klein + Cola Wan2GP)

### Fase 4 (Exportacion para video)
- Compilador nativo para **MiniMax H3** (`wan2gp_compiler.py`) basado en las reglas verificadas en `X:\Wan2GP\models\minimax_h3\prompt_enhancer.py` (Ref2VA 6 secciones, Singularity V2 T2V 4 secciones y modo `continue_last_video`) con glosario de camara y grilla exacta de frames `17n+5` a 24 FPS.
- Exportador de cola JSON nativa para Wan2GP (`GET /api/projects/{id}/export-wan2gp`, CLI `project export-wan2gp` y modal **Cola Wan2GP** en la UI):
  - Por defecto: **480p (`832x480`)**, **`minimax_h3_singularity_v2`** + **`Lightx2v Ref2V Fusion 8 Steps v1.0`** (`8` steps, `guidance_scale=1`, `flow_shift=12`, `euler`).
  - `prompt_enhancer=""` en todas las tareas para evitar que Wan2GP cargue Qwen.
  - Generacion opcional de **fichas de assets** (`1024x1024`) y **first frames** (`832x480`) con **Flux 2 Klein 9B** (`flux2_klein_9b`, 4 steps).

## 0.3.0 — 2026-12-13 (Fase 3 — Continuidad avanzada + Progreso en vivo)

### Fase 3 (Continuidad avanzada)
- Biblia de continuidad editable desde la UI (`PUT /api/projects/{id}/bibles/{scene_id}`) con versionado automatico (`v+1`), marcado `stale` de tomas afectadas y reporte de `locked_conflicts` sin romper tomas bloqueadas.
- Chequeos deterministas de raccord (`validator.py` + `project check`): deteccion de falta de eje de accion en dialogos (`RACCORD_MISSING_AXIS`), riesgo de jump-cut entre tomas consecutivas (`RACCORD_JUMP_CUT_RISK`) y tomas con biblia desactualizada (`BIBLE_VERSION_OUTDATED`).
- Recompilacion rapida de prompt con la biblia vigente (`POST /shots/{shot_id}/recompile-prompt`) y panel de avisos de raccord visible por beat en la UI.
- Banner fijo de progreso en tiempo real etapa por etapa con trabajos en segundo plano (`/direct-job`, `/proposals-job`, `/regen-job`, `/active-job`) y simplificacion de la barra de escena (toma URL/modelo automaticamente del motor local).

## 0.2.0 — 2026-12-13 (Fase 2 — Edicion creativa + LAN/Mobile + Llama integrado)

### Fase 2 (Edicion creativa)
- Propuestas globales alternativas por estilo (`clasico`, `contemplativo`, `dinamico`, `subjetivo`) guardadas en SQLite sin sobrescribir la continuidad principal.
- Comparador lado a lado de propuestas en la UI con activacion que respeta tomas bloqueadas (`locked`).
- Historial visible de versiones por toma en modal `<dialog>` nativo con restauracion a cualquier version previa (`shot history` / `shot restore`).
- Preferencias explicitas del usuario por proyecto (`pacing`, `camera_style`, `detail_shots`, `custom_notes`) inyectadas en Etapa 3 sin inferencia automatica.
- Gestor integrado de `llama-server` (`llama_manager.py`), acceso LAN (`serve --lan`, `iniciar_lan.bat`, `iniciar_lan_bg.bat`, `detener_lan.bat`) y UI mobile-first modernizada con `<dialog>`, `popover="manual"` y drawer deslizable nativo.
- Documentacion de Fase 2: `docs/CONFIGURATION.md`, `docs/LLM_PROVIDER.md` y `docs/USER_GUIDE.md`.

## 0.1.0 — 2026-12-13 (Fase 0 + Fase 1 MVP)

### Fase 0 (Diseno y evaluacion)
- Inspeccion verificada de `E:\llama.cpp` (`llama-server` build `12387`, `profiles.json`) y `X:\Wan2GP` (MiniMax H3 FL2VA/Ref2VA, 24 FPS, ventanas oficiales de 4–15s).
- Esquema JSON versionado (`schema_version = "1.0"`) con campos nucleo, opcionales y campos reservados (`reference_assets`, `first_frame`, `last_frame`, `seed_hint`).
- Pipeline en 6 etapas con salida restringida por `response_format.json_schema` y cache/reanudacion en disco.
- Harness de evaluacion con 8 pasajes (`eval/passages.json`) y pruebas en vivo con `gemma3-4b`, `q38-9b`, `gemma4-26b --reasoning off` y `gemini-3.8-flash`.

### Fase 1 (MVP de direccion)
- Persistencia local en SQLite (`store.py`): proyectos, biblias versionadas, historial de versiones de tomas, proteccion de tomas `locked`, marcado automatico `stale` al editar texto fuente y backup/restore en un solo archivo JSON.
- Regeneracion puntual de una sola toma (`regenerate_single_shot` / `shot regen`) sin alterar el resto de la secuencia.
- Adaptador de exportacion (`exporter.py`): JSON validado, Markdown legible y CSV.
- CLI completa (`project create/list/update-text/direct/export/backup-*`, `shot set-status/regen`, `serve`).
- UI web local minimalista en FastAPI (`http://127.0.0.1:8765`) con confirmacion explicita de privacidad para Gemini.
- Documentacion de Fase 1 (`SETUP_WINDOWS.md`, `ARCHITECTURE.md`, `DATA_SCHEMA.md`, `PROMPT_DESIGN.md`, `KNOWN_LIMITATIONS.md`).
