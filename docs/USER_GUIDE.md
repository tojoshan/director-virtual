# Guia de Usuario — Director Virtual (Fase 1 + Fase 2)

## 1. Iniciar la aplicacion (PC y celular en LAN)

- **Solo en la PC:** `cd X:\director; uv run director-virtual serve` → abre `http://127.0.0.1:8765`.
- **Con acceso desde el celular en Wi-Fi:** doble clic en `X:\director\iniciar_lan.bat` → abre `http://192.168.100.4:8765` en el celular.
- **Encender/apagar `llama-server` desde la propia UI:** en la barra superior **MOTOR LOCAL (llama.cpp)** (o botón **Motor** en celular), elige el perfil (recomendado `gemma4-26b` con `--reasoning off`), pulsa **Iniciar llama-server**, y al terminar pulsa **Detener (liberar VRAM)**.

## 2. Crear un proyecto y dirigir la escena

1. En el panel izquierdo (botón **☰ Proyectos** en celular), escribe un nombre, pega tu narración literaria en prosa, elige límite de clip (`10s` por defecto) e idioma de prompt (`en` recomendado para MiniMax H3) y pulsa **Crear proyecto**.
2. *(Opcional)* Abre **Preferencias explícitas del director** para fijar ritmo, estilo de cámara, frecuencia de detalles o notas concretas.
3. Elige proveedor (`llama.cpp` local o `Gemini` opcional) y enfoque (`clasico`, `contemplativo`, `dinamico`, `subjetivo`) y pulsa **Dirigir escena**.

## 3. Edición creativa, alternativas, bloqueo e historial (Fase 2)

- **Propuestas globales alternativas:** cambia el selector **Enfoque / estilo** (ej. `contemplativo` o `subjetivo`) y pulsa **+ Alternativa**. Se guarda sin tocar tu secuencia ni tu biblia actual.
- **Comparar lado a lado:** abre **Propuestas globales y comparador lado a lado**, elige Propuesta A y Propuesta B, y si prefieres la alternativa pulsa **Activar (respeta locked)**.
- **Control por toma:**
  - **Aprobar / Rechazar / Bloquear (`locked`)**: las tomas bloqueadas nunca se sobrescriben al regenerar la escena ni al activar otra propuesta.
  - **Alternativa**: regenera solo esa toma con una indicación puntual manteniendo la biblia y el resto de la secuencia.
  - **Editar prompt**: guarda una nueva versión en SQLite sin perder las anteriores.
  - **Historial (vN)**: abre el modal de versiones de la toma y permite restaurar cualquier versión previa.
- **Editar el texto fuente:** si modificas la narración original, las tomas afectadas se marcan automáticamente como `stale` sin borrarse.

## 4. Exportar y respaldar

- Desde la UI o CLI: exporta en **JSON** (`schema_version = "1.0"`), **Markdown** o **CSV**.
- Copia de seguridad completa en un solo archivo:
  ```powershell
  uv run director-virtual project backup-export <PROJECT_ID> --output out/backup.json
  uv run director-virtual project backup-import out/backup.json --overwrite
  ```
