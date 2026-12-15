# Limitaciones Conocidas y Funciones Pendientes (Fase 1)

| Area | Estado actual | Detalle |
|---|---|---|
| **Continuidad visual real** | Limitacion del MVP (Seccion 2.3) | La biblia garantiza **continuidad textual** entre prompts, no identidad visual garantizada en el video final. Los campos `reference_assets`, `first_frame`, `last_frame` y `seed_hint` estan reservados para Fase 6. |
| **Integracion con Wan2GP / MiniMax H3** | **Pendiente (Fase 5)** | No se envian trabajos ni se gestionan turnos de GPU todavia. La exportacion JSON/MD/CSV permite usar los prompts manualmente en `X:\Wan2GP`. |
| **Compilador multimodal MiniMax H3** | **Pendiente (Fase 4)** | Actualmente se compila un parrafo visual limpio en ingles; la sintaxis especifica FL2VA (`integrated_multimodal_description`, `overall_soundscape`, `non_diegetic_music`) y Ref2VA se verificara en Fase 4. |
| **Evaluacion completa de 8 pasajes** | Parcial | Se verificaron en vivo `gemma3-4b`, `q38-9b`, `gemma4-26b --reasoning off` y `gemini-3.8-flash` sobre P01. Queda pendiente correr el set completo `P01`–`P08` para puntuacion formal de rubrica. |
| **Propuestas globales alternativas (2–3 estilos)** | **Pendiente (Fase 2)** | Fase 1 incluye regeneracion puntual por toma (`shot regen`), edicion, historial en SQLite y bloqueo; el comparador lado a lado de multiples direcciones globales entra en Fase 2. |
| **Edicion interactiva de segmentacion** | **Pendiente (Fase 2)** | Actualmente la segmentacion se genera en Etapa 1 y la edicion del texto fuente marca tomas como `stale`; la edicion manual de limites de beat antes del desglose entra en Fase 2. |
