"""Interfaz desacoplada de proveedor LLM e implementacion para llama.cpp (llama-server).

Usa salida restringida por JSON Schema (OpenAI-compatible `response_format` soportado
por llama-server con --jinja) mas validacion Pydantic y reintento de reparacion acotado.
"""

from __future__ import annotations

import json
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import TypeVar

import httpx
from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)


@dataclass
class LLMCallMetrics:
    model: str
    stage: str
    elapsed_seconds: float
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    retries: int = 0


@dataclass
class LLMCallResult:
    data: BaseModel
    raw_text: str
    metrics: LLMCallMetrics


class LLMProvider(ABC):
    @abstractmethod
    def health_check(self) -> dict:
        """Verifica que el servidor local este activo y devuelve informacion disponible."""

    @abstractmethod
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
    ) -> tuple[T, LLMCallMetrics]:
        """Ejecuta una llamada estructurada y devuelve el modelo Pydantic validado y metricas."""


class LlamaCppProvider(LLMProvider):
    """Cliente HTTP para llama-server local (por defecto http://127.0.0.1:8080)."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8080",
        model: str = "local-model",
        timeout_seconds: float = 180.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_seconds = timeout_seconds

    def health_check(self) -> dict:
        with httpx.Client(timeout=5.0) as client:
            health_resp = client.get(f"{self.base_url}/health")
            health_data = health_resp.json() if health_resp.headers.get("content-type", "").startswith("application/json") else {"raw": health_resp.text}
            models_data = None
            try:
                m_resp = client.get(f"{self.base_url}/v1/models")
                if m_resp.status_code == 200:
                    models_data = m_resp.json()
            except httpx.HTTPError:
                models_data = None
        return {
            "status_code": health_resp.status_code,
            "health": health_data,
            "models": models_data,
            "base_url": self.base_url,
        }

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
    ) -> tuple[T, LLMCallMetrics]:
        schema = response_model.model_json_schema()
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        t0 = time.perf_counter()
        last_error: Exception | None = None
        prompt_tokens: int | None = None
        completion_tokens: int | None = None

        with httpx.Client(timeout=self.timeout_seconds) as client:
            for attempt in range(max_retries + 1):
                payload: dict = {
                    "model": self.model,
                    "messages": messages,
                    "temperature": temperature,
                    "max_tokens": max_tokens,
                    "response_format": {
                        "type": "json_schema",
                        "json_schema": {
                            "name": response_model.__name__,
                            "strict": True,
                            "schema": schema,
                        },
                    },
                }
                if seed is not None:
                    payload["seed"] = seed

                resp = client.post(f"{self.base_url}/v1/chat/completions", json=payload)
                resp.raise_for_status()
                body = resp.json()

                usage = body.get("usage") or {}
                prompt_tokens = usage.get("prompt_tokens", prompt_tokens)
                completion_tokens = usage.get("completion_tokens", completion_tokens)

                content = body["choices"][0]["message"]["content"]
                cleaned = _extract_json_text(content)

                try:
                    parsed = response_model.model_validate_json(cleaned)
                    elapsed = round(time.perf_counter() - t0, 3)
                    return parsed, LLMCallMetrics(
                        model=body.get("model", self.model),
                        stage=stage,
                        elapsed_seconds=elapsed,
                        prompt_tokens=prompt_tokens,
                        completion_tokens=completion_tokens,
                        retries=attempt,
                    )
                except (ValidationError, json.JSONDecodeError) as exc:
                    last_error = exc
                    if attempt < max_retries:
                        messages = messages + [
                            {"role": "assistant", "content": content},
                            {
                                "role": "user",
                                "content": (
                                    "Tu respuesta anterior no cumple el esquema JSON requerido. "
                                    f"Error de validacion: {exc}. "
                                    "Devuelve UNICAMENTE un objeto JSON valido que cumpla el esquema."
                                ),
                            },
                        ]

        raise RuntimeError(
            f"Fallo en etapa '{stage}' tras {max_retries + 1} intentos. Ultimo error: {last_error}"
        )


def _extract_json_text(text: str) -> str:
    """Limpia bloques markdown ```json ... ``` si el modelo los agrega."""
    stripped = text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        return "\n".join(lines).strip()
    return stripped


class GeminiProvider(LLMProvider):
    """Proveedor externo opcional usando el SDK oficial google-genai (Interactions API).

    Usa `store=False` por privacidad (no retiene el guion en servidores de Google).
    Requiere `GEMINI_API_KEY` en entorno o `.env` y el extra `gemini`.
    """

    def __init__(
        self,
        model: str = "gemini-3.8-flash",
        api_key: str | None = None,
    ) -> None:
        import os

        from dotenv import load_dotenv

        load_dotenv()
        resolved_key = api_key or os.getenv("GEMINI_API_KEY")
        if not resolved_key:
            raise RuntimeError(
                "Falta GEMINI_API_KEY. Definela en tu entorno o en X:\\director\\.env."
            )
        try:
            from google import genai
        except ImportError as exc:
            raise RuntimeError(
                "El paquete google-genai no esta instalado. Ejecuta: uv sync --extra gemini"
            ) from exc

        self.model = model
        self._client = genai.Client(api_key=resolved_key)

    def health_check(self) -> dict:
        return {
            "status_code": 200,
            "provider": "gemini",
            "model": self.model,
            "store": False,
        }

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
    ) -> tuple[T, LLMCallMetrics]:
        schema = response_model.model_json_schema()
        current_input = user_prompt
        t0 = time.perf_counter()
        last_error: Exception | None = None
        prompt_tokens: int | None = None
        completion_tokens: int | None = None

        for attempt in range(max_retries + 1):
            interaction = self._client.interactions.create(
                model=self.model,
                system_instruction=system_prompt,
                input=current_input,
                generation_config={
                    "temperature": temperature,
                    "max_output_tokens": max(max_tokens, 2048),
                    "thinking_level": "low",
                },
                response_format={
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": schema,
                },
                store=False,
            )
            usage = getattr(interaction, "usage", None)
            if usage is not None:
                prompt_tokens = getattr(usage, "total_input_tokens", prompt_tokens)
                completion_tokens = getattr(usage, "total_output_tokens", completion_tokens)

            content = interaction.output_text or ""
            cleaned = _extract_json_text(content)
            try:
                parsed = response_model.model_validate_json(cleaned)
                elapsed = round(time.perf_counter() - t0, 3)
                return parsed, LLMCallMetrics(
                    model=self.model,
                    stage=stage,
                    elapsed_seconds=elapsed,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    retries=attempt,
                )
            except (ValidationError, json.JSONDecodeError) as exc:
                last_error = exc
                if attempt < max_retries:
                    current_input = (
                        f"{user_prompt}\n\n"
                        f"Tu respuesta anterior no cumplio el esquema JSON ({exc}). "
                        "Devuelve UNICAMENTE un objeto JSON valido."
                    )

        raise RuntimeError(
            f"Fallo en etapa '{stage}' (Gemini) tras {max_retries + 1} intentos. Ultimo error: {last_error}"
        )
