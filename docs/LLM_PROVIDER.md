# Contrato de Proveedor LLM (`llm_provider.py`)

Director Virtual desacopla toda la logica de direccion del proveedor LLM mediante la interfaz abstracta `LLMProvider` (`src/director_virtual/llm_provider.py`).

## Metodos requeridos

```python
class LLMProvider(ABC):
    def health_check(self) -> dict: ...
    def generate_structured(
        self,
        *,
        stage: str,
        system_prompt: str,
        user_prompt: str,
        response_model: type[T],
        temperature: float = 0.3,
        seed: int | None = 42,
        max_tokens: int = 2048,
        max_retries: int = 2,
    ) -> tuple[T, LLMCallMetrics]: ...
```

## Proveedores implementados

### 1. `LlamaCppProvider` (por defecto, local-first)
- **Compatibilidad verificada:** `E:\llama.cpp\llama-server.exe` **build `12387`** (`commit a956a852c`).
- **Endpoint:** `POST {base_url}/v1/chat/completions` (por defecto `http://127.0.0.1:8080`).
- **Salida restringida:** envia `response_format: {"type": "json_schema", "json_schema": {"name": ..., "strict": true, "schema": response_model.model_json_schema()}}`.
- **Reparacion:** si la validacion Pydantic falla, reintenta hasta `max_retries` veces devolviendo el mensaje de error exacto.
- **Notas practicas verificadas:**
  - En modelos con pensamiento interno (`gemma4-26b`, `q38-9b`), lanzar `llama-server` con `--reasoning off` para evitar truncamiento de JSON y multiplicar la velocidad x3.
  - Compatible con cualquier servidor local OpenAI-compatible (como Strata) pasando `--url`.

### 2. `GeminiProvider` (opcional externo)
- **SDK:** `google-genai >= 2.25.0` (extra `uv sync --extra gemini`), usando `client.interactions.create(...)` con `response_format={"type": "text", "mime_type": "application/json", "schema": schema}` y `store=False`.
- **Modelo por defecto:** `gemini-3.8-flash` (`thinking_level="low"`, `max_output_tokens >= 2048`).
- **Privacidad:** requiere confirmacion explicita del usuario en CLI (`--yes-send-external` o prompt interactivo) y en la UI (`<dialog id="confirmGeminiDialog">`).

## Como agregar otro proveedor

1. Crear una subclase de `LLMProvider` en `src/director_virtual/llm_provider.py`.
2. Implementar `health_check()` y `generate_structured()` devolviendo `(response_model.model_validate_json(...), LLMCallMetrics(...))`.
3. Registrar el nombre del proveedor en `_build_provider` (`cli.py`) y `_make_provider` (`web.py`).
