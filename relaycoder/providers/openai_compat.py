"""
OpenAI-compatible API provider.

Generic provider for any API endpoint that follows the OpenAI
chat completions format. Supports local LLMs (Ollama, vLLM),
hosted services, and any OpenAI-compatible endpoint.
"""

from __future__ import annotations

import asyncio
from typing import Any, Optional

import httpx

from relaycoder.config import ModelConfig
from relaycoder.core.state import CompletionResult, TokenUsageSnapshot
from relaycoder.providers.base import LLMProvider
from relaycoder.utils.logger import get_logger

logger = get_logger("provider.openai_compat")


class OpenAICompatProvider(LLMProvider):
    """
    Generic OpenAI-compatible API provider.

    Works with any endpoint that implements the OpenAI chat
    completions format: /v1/chat/completions.

    Configure base_url to point at:
    - OpenAI: https://api.openai.com/v1
    - Ollama: http://localhost:11434/v1
    - vLLM: http://localhost:8000/v1
    - Any compatible service
    """

    name = "openai_compat"
    display_name = "OpenAI Compatible"

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.openai.com/v1",
        provider_name: str = "openai_compat",
        provider_display_name: str = "OpenAI Compatible",
        supported_models: Optional[list[str]] = None,
        model_prefix: str = "openai/",
        max_retries: int = 3,
        retry_delay: float = 2.0,
    ):
        super().__init__()
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.name = provider_name
        self.display_name = provider_display_name
        self._supported_models = supported_models or []
        self._model_prefix = model_prefix
        self.max_retries = max_retries
        self.retry_delay = retry_delay
        self._client: Optional[httpx.AsyncClient] = None

        if not api_key or not api_key.strip():
            self.is_enabled = False

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                base_url=self.base_url,
                timeout=httpx.Timeout(120.0, connect=10.0),
            )
        return self._client

    async def close(self):
        if self._client and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

    def _build_headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _strip_model_prefix(self, model: str) -> str:
        """Strip provider prefix for the API call. e.g. 'openai/gpt-4o' → 'gpt-4o'."""
        if self._model_prefix and model.startswith(self._model_prefix):
            return model[len(self._model_prefix):]
        return model

    async def complete(
        self,
        messages: list[dict[str, str]],
        model: Optional[str] = None,
        max_tokens: int = 4096,
        temperature: float = 0.1,
        response_format: Optional[dict] = None,
    ) -> CompletionResult:
        """Send an OpenAI-format chat completion request."""
        model = model or (self._supported_models[0] if self._supported_models else "gpt-4o")
        api_model = self._strip_model_prefix(model)

        payload: dict[str, Any] = {
            "model": api_model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if response_format:
            payload["response_format"] = response_format

        last_error = None

        for attempt in range(self.max_retries):
            try:
                client = await self._get_client()
                # Allow subclasses to specify a custom chat completions path
                completions_path = getattr(self, "completions_path", "/chat/completions")
                response = await client.post(
                    completions_path,
                    headers=self._build_headers(),
                    json=payload,
                )

                if response.status_code == 200:
                    result = self._parse_response(response.json(), model)
                    if result.success:
                        self.health.record_success(result.token_usage.total_tokens)
                    return result
                elif response.status_code == 429:
                    retry_after = float(response.headers.get("retry-after", "10"))
                    self.health.record_failure("Rate limited", is_rate_limit=True)
                    last_error = f"Rate limited ({retry_after}s)"
                    await asyncio.sleep(min(retry_after, 30))
                    continue
                elif response.status_code == 401:
                    self.health.record_failure("Invalid API key")
                    self.is_enabled = False
                    return CompletionResult(success=False, error="API key invalid", model=model)
                else:
                    try:
                        err_body = response.json().get("error", {}).get("message", "")
                    except Exception:
                        err_body = response.text[:200]
                    last_error = f"HTTP {response.status_code}: {err_body[:100]}"
                    self.health.record_failure(last_error)

            except httpx.TimeoutException:
                last_error = "Request timed out"
                self.health.record_failure(last_error)
            except httpx.ConnectError:
                last_error = "Connection failed"
                self.health.record_failure(last_error)
            except Exception as e:
                last_error = str(e)
                self.health.record_failure(last_error)

            if attempt < self.max_retries - 1:
                delay = self.retry_delay * (2 ** min(attempt, 3))
                await asyncio.sleep(delay)

        return CompletionResult(
            success=False,
            error=f"Retries exhausted: {last_error}",
            model=model,
        )

    def _parse_response(self, data: dict[str, Any], model: str) -> CompletionResult:
        """Parse standard OpenAI-format response."""
        choices = data.get("choices", [])
        if not choices:
            return CompletionResult(success=False, error="No choices", model=model)

        choice = choices[0]
        message = choice.get("message", {})
        usage = data.get("usage", {})

        token_usage = TokenUsageSnapshot(
            prompt_tokens=usage.get("prompt_tokens", 0),
            completion_tokens=usage.get("completion_tokens", 0),
            total_tokens=usage.get("total_tokens", 0),
            estimated_cost=0.0,
            model=data.get("model", model),
            context_window=ModelConfig.get_context_window(model),
        )

        return CompletionResult(
            content=message.get("content", ""),
            model=data.get("model", model),
            finish_reason=choice.get("finish_reason", ""),
            token_usage=token_usage,
            raw_response=data,
            success=True,
        )

    async def health_check(self) -> bool:
        """Check connectivity to the API endpoint."""
        if not self.is_enabled:
            return False
        try:
            client = await self._get_client()
            response = await client.get("/models", headers=self._build_headers())
            ok = response.status_code in (200, 401)  # 401 means endpoint exists
            if response.status_code == 200:
                self.health.record_success()
            return ok
        except Exception as e:
            self.health.record_failure(str(e))
            return False

    def supports_model(self, model: str) -> bool:
        if self._supported_models:
            return model in self._supported_models
        return model.startswith(self._model_prefix)

    def get_available_models(self) -> list[str]:
        return list(self._supported_models)
