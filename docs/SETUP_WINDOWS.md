# Instalacion y ejecucion en Windows (nativo, sin Docker ni WSL)

## 1. Requisitos previos

- Windows 10/11 (x64)
- Python 3.12+ (verificado en CPython 3.14.0)
- `uv` en el PATH
- `E:\llama.cpp\llama-server.exe` (verificado en build `12387`) con al menos un modelo GGUF (recomendado: `gemma4-26b` o `q38-9b`).

## 2. Instalacion del proyecto

```powershell
cd X:\director
# Instalacion local pura (sin dependencias cloud):
uv sync --extra dev

# Opcional: incluir SDK de Google Gemini (proveedor secundario opcional)
uv sync --extra dev --extra gemini
```

## 3. Verificacion de pruebas

```powershell
cd X:\director
uv run pytest -v
```

## 4. Levantar `llama-server` en local

Recomendado para maxima calidad en RTX 5070 12 GB (4.6 GB VRAM, MoE en CPU, sin tokens de razonamiento ocultos):

```powershell
& "E:\llama.cpp\llama-server.exe" `
  -m "E:\HuggingFace\hub\models--google--gemma-4-26B-A4B-it-qat-q4_0-gguf\snapshots\d1c082be9cf3c8a514acf63b8761f4b41935842e\gemma-4-26B_q4_0-it.gguf" `
  -ngl 99 --n-cpu-moe 99 -c 16384 -ctk q4_0 -ctv q4_0 -fa on -np 1 `
  --host 127.0.0.1 --port 8080 --jinja --reasoning off
```

Comprobar conexion desde Director Virtual:

```powershell
cd X:\director
uv run director-virtual check-server --url http://127.0.0.1:8080
```

## 5. Flujo completo por CLI (Fase 1)

```powershell
cd X:\director
uv run director-virtual project create --name "Astronauta" --text "El astronauta esta en la puerta de su habitacion de nino, en la casa de sus padres, y se despide nostalgicamente."
uv run director-virtual project list
uv run director-virtual project direct <PROJECT_ID>
uv run director-virtual shot set-status <PROJECT_ID> S01-SH001 locked
uv run director-virtual project export <PROJECT_ID> --format md --output out/astronauta.md
uv run director-virtual project export <PROJECT_ID> --format csv --output out/astronauta.csv
uv run director-virtual project export <PROJECT_ID> --format json --output out/astronauta.json
```

## 6. UI local y acceso en LAN (compatible con celular/tablet)

```powershell
cd X:\director
# Solo esta PC:
uv run director-virtual serve
# -> http://127.0.0.1:8765

# Con acceso en red local (LAN / celular) — o doble clic en X:\director\iniciar_lan.bat:
uv run director-virtual serve --lan
# -> muestra la IP LAN exacta, p. ej. http://192.168.x.x:8765
```

- Desde la propia UI (en PC o celular) puedes iniciar y detener `llama-server` con cualquier perfil de `E:\llama.cpp\launch\profiles.json` sin exponer `llama-server` a la red (el celular solo habla con el puerto `8765`).
- Si tu celular no puede abrir `http://<IP_LAN>:8765`, permite el puerto `8765` (o `python.exe`) en el **Firewall de Windows** para redes privadas.

## 7. Proveedor opcional Gemini (solo bajo consentimiento explicito)

1. Copiar `.env.example` a `.env` y colocar `GEMINI_API_KEY=<tu_clave>` (el archivo `.env` esta ignorado en `.gitignore`).
2. Usar `--provider gemini` en CLI (pedira confirmacion antes de enviar el texto) o seleccionar **Gemini** en la UI (pedira confirmacion en pantalla). Usa `store=False`.
