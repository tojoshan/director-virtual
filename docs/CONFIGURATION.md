# Configuracion — Director Virtual

> **Regla de seguridad:** Nunca guardar claves reales ni secretos en el repositorio. Usar `.env` (ignorado en `.gitignore`) o variables de entorno del sistema.

## Variables de entorno

| Variable | Por defecto | Descripcion |
|---|---|---|
| `LLAMA_PROFILES_PATH` | `E:\llama.cpp\launch\profiles.json` | Ruta al archivo de perfiles de `llama.cpp` que lee el gestor integrado. |
| `LLAMA_SERVER_EXE` | `E:\llama.cpp\llama-server.exe` | Ejecutable por defecto de `llama-server` (si un perfil no define `exe` propio). |
| `GEMINI_API_KEY` | *(vacio)* | Clave opcional de Google AI Studio para `--provider gemini` (solo bajo consentimiento explicito). |

## Parametros configurables por proyecto (SQLite)

- `aspect_ratio`: por defecto `16:9`
- `clip_duration_min`: por defecto `4.0` s (minimo oficial de MiniMax H3)
- `clip_duration_limit`: por defecto `10.0` s (rango oficial MiniMax H3: 4–15 s por ventana)
- `prompt_language`: `en` (por defecto) o `es`
- `preferences` (explicitas del usuario, nunca inferidas automaticamente):
  - `pacing`: `lento | medio | dinamico`
  - `camera_style`: `contenido | equilibrado | expresivo`
  - `detail_shots`: `minimos | narrativos | frecuentes`
  - `custom_notes`: indicaciones libres del director

## Parametros de ejecucion del servidor web y `llama-server`

- **UI local:** `uv run director-virtual serve` (`http://127.0.0.1:8765`)
- **UI con acceso LAN / mobile:** `uv run director-virtual serve --lan --port 8765` (o doble clic en `X:\director\iniciar_lan.bat`)
- **Motor local `llama-server`:** gestionable desde la barra superior de la UI (`ctx` 8K/16K/32K, `--reasoning off` activado por defecto, puerto `8080`).
