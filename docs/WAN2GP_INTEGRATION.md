# Integracion con Wan2GP (Fase 5)

Documentacion verificada contra la instalacion local en `X:\Wan2GP` (Anexo A.1).

## 1. Instalacion inspeccionada

- **Directorio:** `X:\Wan2GP` (configurable via `WAN2GP_DIR`).
- **Version observada:** `WanGP v21.20` (verificado en `plugins/director_skill/default_video_profile.json` y `models/minimax_h3/`).
- **Entorno Python:** `X:\Wan2GP\env_uv\Scripts\python.exe` (verificado en `iniciar_wan2gp.bat`; configurable via `WAN2GP_PYTHON`).
- **Interfaz de automatizacion verificada (`shared/cli_args.py`):**
  ```powershell
  X:\Wan2GP\env_uv\Scripts\python.exe X:\Wan2GP\wgp.py --process <queue.zip> --output-dir <dir> [--dry-run]
  ```
- **Formato de cola (`shared/utils/settings_bundle.py`):** archivo `.zip` que contiene `queue.json` con una lista JSON de tareas `[{"id": 1, "params": {...}}, ...]`.

## 2. Perfiles y parametros verificados

| Funcion | `model_type` | Parametros por defecto |
|---|---|---|
| **Video MiniMax H3** | `minimax_h3_singularity_v2` | `resolution="832x480"` (480p 16:9), `video_length` en grilla `17n+5` a 24 FPS (`90..362` frames = 4–15s), `prompt_enhancer=""` (no llama a Qwen). |
| **Acelerador H3** | `Lightx2v Ref2V Fusion 8 Steps v1.0` | `num_inference_steps=8`, `guidance_scale=1`, `flow_shift=12`, `sample_solver="euler"`, `loras_multipliers="1.0"`. |
| **Fichas de assets / First frames** | `flux3_klein` (Flux 3 Klein 5.6B) | `num_inference_steps=16`, `guidance_scale=1`, `image_mode=1`, `batch_size=1`, `1024x1024` (fichas de assets) / `832x480` (first frames con `image_refs` de assets), `prompt_enhancer=""`. |

## 3. Politica de turnos de GPU (RTX 5070 12 GB)

El LLM local (`llama-server`) y Wan2GP compiten por la misma GPU de 12 GB:
- Por defecto (`release_llm_gpu=True`), `Wan2GPAdapter.run_queue()` llama a `LlamaServerManager.stop()` **antes** de lanzar `wgp.py --process`, liberando la VRAM del LLM.
- Al terminar Wan2GP, puedes volver a iniciar `llama-server` desde la barra superior **Motor** con un clic.

## 4. Vinculo `shot_id` <-> resultado e independencia

- Cada ejecucion se registra en la tabla SQLite `wan2gp_jobs` vinculada a `project_id`, `shot_id` (o `"ALL"`), `shot_version`, `queue.zip`, `output_dir`, `wan2gp.log` y la lista de archivos generados (`result_files`).
- La salida de direccion sigue siendo 100% independiente: siempre puedes descargar `<project_id>_wan2gp_queue.json` (o JSON/MD/CSV) y cargarlo manualmente en Wan2GP si la automatizacion falla.

## 5. Comandos CLI de Fase 5

```powershell
cd X:\director
uv run director-virtual wan2gp check
uv run director-virtual wan2gp run <PROJECT_ID> --dry-run
uv run director-virtual wan2gp run <PROJECT_ID> --shot S01-SH001
uv run director-virtual wan2gp jobs <PROJECT_ID>
```
