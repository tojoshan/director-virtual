# Limitaciones Conocidas (v0.7.0)

Estado real del proyecto tras completar las Fases 0 a 7 y el rediseño Studio UI:

| Area | Estado actual | Detalle |
|---|---|---|
| **Continuidad visual generativa** | Inherente a los modelos | Las fichas de referencia (`Flux 3 Klein 5.6B`, `video_prompt_type="I"`, `<ref_image_0>`) y `MiniMax H3 Ref2VA` anclan identidad y vestuario, pero la consistencia final entre planos sigue sujeta a la varianza del modelo de difusion (mitigada con aprobacion/desaprobacion y regeneracion por nueva semilla). |
| **Memoria VRAM en 33B (`RTX 5070 12 GB`)** | Mitigada | Con `minimax_h3_singularity_v2` (33B), clips >8s (`>192` frames) en una sola pasada pueden superar 12 GB de VRAM; se mitiga con `sliding_window_size=192`, `remove_background_images_ref=0` (sin U2NET) y selector a variantes pruned 20B (`singularity_v2_pruned` / `ref2va_pruned_pdd`). |
| **Sin API REST de colas en Wan2GP v21.20** | Limitacion externa | `X:\Wan2GP` no expone un endpoint REST generico para encolar JSONs por HTTP; la integracion usa la interfaz headless oficial (`wgp.py --process <queue.zip> --output-dir <dir>`) o la descarga de `queue.zip` autocontenido. |
| **Evaluacion formal completa (`P01`–`P08`)** | Parcial | Se verificaron en vivo `gemma3-4b`, `q38-9b`, `gemma4-26b --reasoning off` y `gemini-3.8-flash` sobre `P01`. Queda pendiente ejecutar y puntuar formalmente el set completo `P01`–`P08`. |
| **Edicion manual de limites de beat** | No implementado | La segmentacion se genera en Etapa 1 y editar el texto fuente marca tomas como `stale`, pero no existe editor interactivo de cortes de beat previo al desglose. |
| **Portapapeles en HTTP LAN** | Restriccion del navegador | En navegadores moviles sobre `http://` (sin HTTPS), `navigator.clipboard` puede bloquearse; la UI muestra aviso claro para copiar manualmente desde el `<textarea>`. |
