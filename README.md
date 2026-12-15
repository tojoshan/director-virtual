# Director Virtual

Sistema local (**Windows nativo, sin Docker ni WSL**) que transforma narracion literaria en un desglose cinematografico de tomas con biblia de continuidad textual y prompts listos para generacion de video (**Wan2GP + MiniMax H3**).

## Estado del proyecto (Fases 0 a 7 completadas)

| Capacidad | Estado |
|---|---|
| Inspeccion de entorno (`E:\llama.cpp` build `12387` + `X:\Wan2GP` MiniMax H3 + Flux 3 Klein 5.6B) | Implementado |
| Esquema JSON versionado (`schema_version = "1.0"`) con campos nucleo, opcionales y reservados | Implementado |
| Pipeline en 6 etapas con salida restringida (`json_schema`), cache/reanudacion y progreso en vivo | Implementado |
| Validaciones deterministas + chequeos de raccord (`RACCORD_MISSING_AXIS`, `RACCORD_JUMP_CUT_RISK`, `BIBLE_VERSION_OUTDATED`) | Implementado (Fase 3) |
| Biblia de continuidad persistente editable con versionado, marcado `stale` y recompilacion de prompts | Implementado (Fase 3) |
| Persistencia local en SQLite (proyectos, historial de versiones, `locked`, `stale`, backup en 1 archivo) | Implementado |
| Regeneracion puntual de 1 toma sin alterar el resto de la secuencia | Implementado |
| Exportacion a JSON validado, Markdown legible y CSV | Implementado |
| UI local minimalista en FastAPI (`http://127.0.0.1:8765`, modo `--lan` mobile-first, tema oscuro Cinema Studio, solapas por paso y lightbox) | Implementado |
| Proveedor externo opcional `GeminiProvider` (`google-genai`, `store=False`, consentimiento explicito) | Implementado (Fase 7) |
| Edicion avanzada, propuestas globales alternativas, comparador lado a lado, historial/restauracion y preferencias explicitas | Implementado (Fase 2) |
| Gestor integrado de `llama-server` desde UI/CLI + acceso LAN + cierre automatico por Windows Job Object (`KILL_ON_JOB_CLOSE`) | Implementado |
| Compilador MiniMax H3 (100% EN, selector 33B / Pruned 20B / Pruned PDD 20B, H3 Check, U2NET off) + Flux 3 Klein 5.6B (`<ref_image_0>` + `video_prompt_type="I"`) + `queue.zip` autocontenido | Implementado (Fase 4–6) |
| Integracion headless con `X:\Wan2GP` (`--process`, `--dry-run`), turnos de GPU, cancelacion universal de tareas y reanudacion de colas | Implementado (Fase 5) |
| Referencias visuales, First Frames y videos reproducibles en UI con aprobacion/desaprobacion y regeneracion masiva por nueva semilla | Implementado (Fase 6) |

## Inicio rapido (Windows)

```powershell
cd X:\director
uv sync --extra dev
uv run pytest -v

# Iniciar UI local (o usar iniciar_lan.bat para acceso desde celular en LAN):
uv run director-virtual serve --lan
# -> http://127.0.0.1:8765
```

Consulta [docs/SETUP_WINDOWS.md](docs/SETUP_WINDOWS.md) para levantar `llama-server` con `gemma4-26b --reasoning off`, usar la CLI completa o activar el proveedor opcional Gemini.

## Documentacion

- [DESIGN.md](DESIGN.md) — Sistema de diseno visual (Obsidian / Cinema Studio, tema oscuro por defecto, tipografia y componentes).
- [docs/SETUP_WINDOWS.md](docs/SETUP_WINDOWS.md) — Instalacion, comandos exactos y comprobaciones en Windows.
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — Diagrama, modulos, responsabilidades y flujo de datos.
- [docs/DATA_SCHEMA.md](docs/DATA_SCHEMA.md) — Contrato JSON `1.0` y reglas de validacion determinista.
- [docs/PROMPT_DESIGN.md](docs/PROMPT_DESIGN.md) — Diseno de prompts por etapa y hallazgos verificados.
- [docs/DECISIONS.md](docs/DECISIONS.md) — Decisiones tecnicas y capacidades verificadas del entorno.
- [docs/EVALUATION.md](docs/EVALUATION.md) — Set de pasajes, rubrica y comparativa medida de modelos.
- [docs/CONFIGURATION.md](docs/CONFIGURATION.md) — Variables, perfiles y configuracion del proyecto.
- [docs/LLM_PROVIDER.md](docs/LLM_PROVIDER.md) — Contrato del proveedor LLM (`llama.cpp` y `Gemini`).
- [docs/USER_GUIDE.md](docs/USER_GUIDE.md) — Guia paso a paso (PC, celular en LAN, propuestas, bloqueo e historial).
- [docs/WAN2GP_INTEGRATION.md](docs/WAN2GP_INTEGRATION.md) — Integracion verificada con `X:\Wan2GP`, turnos de GPU y CLI headless.
- [docs/KNOWN_LIMITATIONS.md](docs/KNOWN_LIMITATIONS.md) — Limitaciones actuales y funciones pendientes.
- [CHANGELOG.md](CHANGELOG.md) — Historial de cambios.
