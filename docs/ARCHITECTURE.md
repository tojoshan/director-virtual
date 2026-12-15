# Arquitectura — Director Virtual (Fase 1)

## Diagrama de flujo de datos

```mermaid
flowchart LR
  Input["Narracion literaria (CLI o UI local)"] --> S1["Etapa 1: Segmentacion"]
  S1 --> S2["Etapa 2: Analisis (Paso A) + Biblia"]
  S2 --> S3["Etapa 3: Plan de cobertura (Paso B)"]
  S3 --> S4["Etapa 4: Detalle por toma"]
  S4 --> S5["Etapa 5: Validacion determinista (codigo)"]
  S5 --> S6["Etapa 6: Compilacion de prompt"]
  S6 --> Store["ProjectStore (SQLite)"]
  Store --> Exp["Exporter (JSON / Markdown / CSV)"]
  Store --> UI["FastAPI UI local (127.0.0.1:8765)"]
```

## Modulos (`src/director_virtual/`)

| Modulo | Responsabilidad | Estado |
|---|---|---|
| `schemas.py` | Contratos Pydantic v2 (`schema_version = "1.0"`), campos nucleo, opcionales y reservados (`reference_assets`, `first_frame`, `last_frame`, `seed_hint`). | Implementado |
| `llm_provider.py` | Interfaz desacoplada `LLMProvider`, `LlamaCppProvider` (`response_format.json_schema`) y `GeminiProvider` opcional (`google-genai`, `store=False`). | Implementado |
| `llama_manager.py` | Gestor integrado de `llama-server.exe`: lee `E:\llama.cpp\launch\profiles.json`, inicia/detiene modelos desde la UI/CLI y libera VRAM al cerrar. | Implementado |
| `pipeline.py` | Pipeline en 6 etapas con persistencia/reanudacion por etapa + `regenerate_single_shot` para alternativas puntuales. | Implementado |
| `validator.py` | Validaciones deterministas en codigo (duracion min/max, division automatica de clips, IDs de biblia, `camera_movement != subject_movement`, `source_span`, deteccion de fugas de IDs). | Implementado |
| `store.py` | Persistencia local en `sqlite3`: proyectos, biblias versionadas, historial de versiones de tomas, proteccion de `locked`, deteccion de `stale` al editar texto, backup/restore en un solo archivo. | Implementado |
| `exporter.py` | Exportacion a JSON validado, Markdown legible y CSV. | Implementado |
| `eval_harness.py` | Harness de evaluacion de Fase 0 con 8 pasajes y reporte para rubrica. | Implementado |
| `cli.py` | Interfaz de linea de comandos Typer (`check-server`, `run`, `eval-run`, `project *`, `shot *`, `serve`). | Implementado |
| `web.py` + `static/index.html` | Servidor FastAPI + UI local minimalista en `localhost`. | Implementado |
| `wan2gp_adapter` | Integracion con `X:\Wan2GP` y turnos de GPU. | Pendiente (Fase 5) |
