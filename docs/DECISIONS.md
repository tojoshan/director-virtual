# Decisiones Tecnicas — Director Virtual

Registro de decisiones relevantes de arquitectura, entorno y alcance (PRD v0.3, Fase 0).

---

## DEC-001: Stack tecnologico (Windows nativo, sin Docker ni WSL)

- **Decision:** **Python 3.12 + `uv` + Pydantic v2 + Typer + httpx + SQLite** (nativo de Python). UI local prevista en Fase 1-2 con FastAPI + web liviana en `localhost`.
- **Alternativa descartada:** Node.js / TypeScript + `pnpm` + Zod + SQLite nativo.
- **Motivo:**
  1. Cero dependencia de Docker o WSL; `uv` y `sqlite3` funcionan directo en Windows sin compilar binarios nativos.
  2. `pydantic` v2 unifica definicion de modelos, validacion determinista y generacion automatica del JSON Schema enviado a `llama-server`.
  3. Mismo ecosistema Python que `Wan2GP` (`X:\Wan2GP`), lo que simplifica la futura integracion (Fase 5 y 6).
- **Estado:** Aprobada por el propietario.

## DEC-002: Ubicacion del proyecto

- **Decision:** `X:\director`.
- **Estado:** Aprobada por el propietario.

## DEC-003: Proveedor LLM local verificado (`E:\llama.cpp`)

- **Verificado en el entorno:**
  - Lanzador y perfiles existentes en `E:\llama.cpp\launch\llama.ps1` y `E:\llama.cpp\launch\profiles.json`.
  - Puerto por defecto: `http://127.0.0.1:8080` (`/health`, `/v1/models`, `/v1/chat/completions`).
  - Todos los perfiles se lanzan con `--jinja`, `-ctk q4_0 -ctv q4_0 -fa on -np 1`.
  - Hardware confirmado en `profiles.json`: RTX 5070 12 GB VRAM (los MoE usan `--n-cpu-moe 99`).
  - Fork adicional disponible para modelos 1-bit/ternarios: `E:\prism-llamacpp\build\bin\llama-server.exe`.
- **Salida restringida:** Se utiliza `response_format: {"type": "json_schema", "json_schema": {...}}` sobre `/v1/chat/completions`, mas validacion Pydantic y reintento de reparacion acotado (`max_retries=2`).
- **Verificado en vivo (13/12/2026):** `E:\llama.cpp\llama-server.exe` **version 1.0.0-dev (build 12387, commit a956a852c)** acepta `response_format: {"type": "json_schema", "json_schema": {"strict": true, ...}}` nativamente sobre `/v1/chat/completions` en las 6 etapas del pipeline (verificado con `gemma3-4b` y `q38-9b`). Nota tecnica: en etapa 6 conviene enviar resumen en texto plano + `max_tokens=512` (enviar JSON crudo con `max_tokens=2048` provoco bucles de repeticion en modelos 4B).

## DEC-004: Capacidades verificadas de Wan2GP y MiniMax H3 (`X:\Wan2GP`)

Inspeccion de solo lectura sobre `X:\Wan2GP\defaults\minimax_h3_*.json` y `X:\Wan2GP\models\minimax_h3\minimax_h3_handler.py`:

- **Modelos disponibles en Wan2GP:** Familia **MiniMax H3** (`minimax_h3_fl2va`, `minimax_h3_ref2va`, variantes pruned/hyperflow/pdd/veda, `minimax_h3_image`).
- **FPS nativo:** `24 FPS`.
- **Duracion oficial por ventana de generacion:** **4 a 15 segundos** por ventana (`17n + 5` frames; p. ej. 15 s = 362 frames a 24 fps). Videos mas largos requieren sliding windows.
- **Limite de clip por defecto en Director Virtual:** Se fija inicialmente en **10.0 segundos** (configurable por proyecto con `--clip-limit`) para mantener margen seguro dentro de una sola ventana sin depender de sliding windows; los prompts de ejemplo de Wan2GP usan planos de ~5 segundos.
- **Referencias visuales (para Fase 6):** `minimax_h3_fl2va` soporta `first_frame` / `last_frame` e inyeccion de frames; `minimax_h3_ref2va` soporta hasta 9 imagenes de referencia (`<Picture N>`), 3 videos y 3 audios. Los campos `reference_assets`, `first_frame`, `last_frame` y `seed_hint` ya quedan reservados en `Shot` desde la Fase 0/1.
- **Negative prompt:** No asumir soporte universal en MiniMax H3 (en `h3_image.py` figura `"no_negative_prompt": True`; los defaults de `fl2va` y `ref2va` no incluyen `negative_prompt`). El compilador de prompts usa descripciones afirmativas por defecto.
- **Formato de prompt de MiniMax H3 (nota para Fase 4):** Los perfiles de Wan2GP usan bloques estructurados (`integrated_multimodal_description` / `overall_soundscape` / `non_diegetic_music` en FL2VA y sintaxis de 6 secciones en Ref2VA). En Fase 4 se construira un compilador especifico validado contra generaciones reales.

## DEC-005: Relacion con otros sistemas del propietario (riesgo de solapamiento)

- **Decision inicial:** Disenar **Director Virtual** como un modulo desacoplado de direccion cinematografica cuyo producto principal es un **contrato JSON estable (`schema_version = "1.0"`)**, consumible por otros flujos o herramientas (como Wan2GP / orquestadores externos) sin acoplarse a ellos en el MVP.
- **Estado:** Propuesta inicial; confirmar con el propietario si desea exportar directamente al formato de algun otro flujo existente en Fase 4.
