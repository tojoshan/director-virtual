# Diseno de Prompts y Estrategia de Direccion (Fase 1)

## Separacion en 6 etapas (`pipeline.py`)

1. **Etapa 1 (`SYSTEM_STAGE1` — Segmentacion):** Detecta cambios reales de lugar, tiempo, personajes o accion. Evita convertir cada frase en una toma o duplicar el mismo texto en beats solapados.
2. **Etapa 2 (`SYSTEM_STAGE2` — Paso A, Analisis):** Define intencion dramatica, arco emocional, informacion visual necesaria y crea las entidades de la **Biblia de continuidad** (`CHAR-*`, `LOC-*`, `PROP-*`) con descripciones canonicas estables. Respeta temporalidad y edad implicita sin escribir prompts de video todavia.
3. **Etapa 3 (`SYSTEM_STAGE3` — Paso B, Plan de cobertura):** Diseña 3 a 6 tomas diferenciadas por beat dentro del rango de duracion del modelo (`4.0s`–`10.0s` por defecto para MiniMax H3), variando escalas y angulos con intencion narrativa.
4. **Etapa 4 (`SYSTEM_STAGE4` — Detalle por toma):** Una llamada por toma con contexto acotado (beat + biblia + resumen de las ultimas 4 tomas). Separa estrictamente `camera_movement` (con motivacion) de `subject_movement`.
5. **Etapa 5 (`validator.py` — Validacion determinista):** Verifica en codigo todas las invariantes estructurales y de continuidad basica.
6. **Etapa 6 (`SYSTEM_STAGE6` — Compilacion de prompt):** Convierte la toma validada + descripciones canonicas en un parrafo autonomo (60–110 palabras) en el idioma configurado (`en` por defecto). Prohibe imprimir IDs internos (`CHAR-*`, `LOC-*`).

## Reglas verificadas en Fase 0

- **Salida restringida:** `llama-server` (build `12387`) aplica `response_format.json_schema` (`strict: true`) en todas las etapas.
- **Idioma en Etapa 6:** Cuando `prompt_language == "en"`, el `user_prompt` de Etapa 6 se redacta en ingles para evitar mezcla ES/EN en modelos locales de 9B–26B.
- **Modelos con razonamiento interno:** `gemma4-26b` debe lanzarse con `--reasoning off`; `gemini-3.8-flash` usa `thinking_level="low"` y `max_output_tokens >= 2048`.
- **Verificado contra `X:\Wan2GP` (Fase 4 — `wan2gp_compiler.py`):**
  - Reglas oficiales extraidas de `X:\Wan2GP\models\minimax_h3\prompt_enhancer.py` y `X:\Wan2GP\defaults\minimax_h3_singularity_v2.json`.
  - **Ref2VA (6 secciones en orden, sin lineas en blanco internas):** `subject_definitions`, `summary`, `retention_analysis`, `detailed_description`, `overall_soundscape`, `non_diegetic_music`.
  - **T2V Singularity V2 (4 secciones):** `summary`, `detailed_description`, `overall_soundscape`, `non_diegetic_music`.
  - **Perfil por defecto en cola Wan2GP:** `minimax_h3_singularity_v2` a **480p** (`832x480`), acelerador **Lightx2v Ref2V Fusion 8 Steps v1.0** (`8` steps, `guidance_scale=1`, `flow_shift=12`, `euler`), `video_length` alineado a grilla `17n+5` (24 FPS), y `prompt_enhancer=""` para no invocar Qwen en Wan2GP.
  - **Fichas de assets y first frames:** `flux2_klein_9b` (`4` steps, `1024x1024` para fichas de referencia y `832x480` para first frames).
