"""
Direct Anthropic API provider.

Implements the LLMProvider interface for direct Anthropic Messages API
access. Converts between Anthropic's message format and RelayCoder's
standard CompletionResult.
"""

from __future__ import annotations

from typing import Any, Optional

import httpx

from relaycoder.config import ModelConfig
from relaycoder.core.state import CompletionResult, TokenUsageSnapshot
from relaycoder.providers.base import LLMProvider
from relaycoder.utils.logger import get_logger

logger = get_logger("provider.anthropic")

# Anthropic model ID mapping: strip 'anthropic/' prefix for direct API
_STRIP_PREFIX = "anthropic/"


class AnthropicProvider(LLMProvider):
    """
    Direct Anthropic Messages API provider.

    Bypasses OpenRouter for direct access to Claude models.
    Handles Anthropic-specific message format conversion.
    """

    name = "anthropic"
    display_name = "Anthropic (Direct)"

    SUPPORTED_MODELS = [
        "anthropic/claude-sonnet-4",
        "anthropic/claude-sonnet-4-20250514",
        "anthropic/claude-3.5-sonnet",
        "anthropic/claude-3-haiku",
        "anthropic/claude-3-opus",
    ]

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.anthropic.com",
        max_retries: int = 3,
        retry_delay: float = 2.0,
    ):
        super().__init__()
        self.api_key = api_key
        self.base_url = base_url
        self.max_retries = max_retries
        self.retry_delay = retry_delay
        self._client: Optional[httpx.AsyncClient] = None

        if not api_key or not api_key.strip():
            self.is_enabled = False
            logger.warning("anthropic_no_key", msg="No API key provided.")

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

    def _to_anthropic_model(self, model: str) -> str:
        """Convert 'anthropic/claude-sonnet-4' → 'claude-sonnet-4'."""
        if model.startswith(_STRIP_PREFIX):
            return model[len(_STRIP_PREFIX):]
        return model

    def _build_headers(self) -> dict[str, str]:
        return {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }

    def _convert_messages(
        self, messages: list[dict[str, str]]
    ) -> tuple[str, list[dict[str, str]]]:
        """
        Convert OpenAI-style messages to Anthropic format.

        Anthropic requires system prompt as a separate top-level field,
        not in the messages array.

        Returns:
            (system_prompt, filtered_messages)
        """
        system = ""
        filtered = []
        for msg in messages:
            if msg.get("role") == "system":
                system = msg.get("content", "")
            else:
                filtered.append({
                    "role": msg.get("role", "user"),
                    "content": msg.get("content", ""),
                })
        # Ensure at least one user message
        if not filtered:
            filtered.append({"role": "user", "content": "Continue."})
        return system, filtered

    async def complete(
        self,
        messages: list[dict[str, str]],
        model: Optional[str] = None,
        max_tokens: int = 4096,
        temperature: float = 0.1,
        response_format: Optional[dict] = None,
    ) -> CompletionResult:
        """Send a completion request to the Anthropic Messages API."""
        model = model or "anthropic/claude-sonnet-4"
        anthropic_model = self._to_anthropic_model(model)

        system_prompt, api_messages = self._convert_messages(messages)

        payload: dict[str, Any] = {
            "model": anthropic_model,
            "messages": api_messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if system_prompt:
            payload["system"] = system_prompt

        import asyncio
        last_error = None

        for attempt in range(self.max_retries):
            try:
                client = await self._get_client()
                response = await client.post(
                    "/v1/messages",
                    headers=self._build_headers(),
                    json=payload,
                )

                if response.status_code == 200:
                    result = self._parse_response(response.json(), model)
                    if result.success:
                        self.health.record_success(result.token_usage.total_tokens)
                    return result
                elif response.status_code == 429:
                    retry_after = float(response.headers.get("retry-after", "30"))
                    self.health.record_failure("Rate limited", is_rate_limit=True)
                    last_error = f"Rate limited ({retry_after}s)"
                    logger.warning("anthropic_rate_limited", retry_after=retry_after)
                    await asyncio.sleep(min(retry_after, 30))
                    continue
                elif response.status_code == 401:
                    self.health.record_failure("Invalid API key")
                    self.is_enabled = False
                    return CompletionResult(success=False, error="Anthropic API key invalid", model=model)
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
            error=f"Anthropic retries exhausted: {last_error}",
            model=model,
        )

    def _parse_response(self, data: dict[str, Any], model: str) -> CompletionResult:
        """Parse Anthropic Messages API response."""
        content_blocks = data.get("content", [])
        text_parts = []
        for block in content_blocks:
            if block.get("type") == "text":
                text_parts.append(block.get("text", ""))

        content = "\n".join(text_parts)
        usage = data.get("usage", {})

        token_usage = TokenUsageSnapshot(
            prompt_tokens=usage.get("input_tokens", 0),
            completion_tokens=usage.get("output_tokens", 0),
            total_tokens=usage.get("input_tokens", 0) + usage.get("output_tokens", 0),
            estimated_cost=0.0,  # Anthropic doesn't return cost in response
            model=data.get("model", model),
            context_window=ModelConfig.get_context_window(model),
        )

        return CompletionResult(
            content=content,
            model=data.get("model", model),
            finish_reason=data.get("stop_reason", ""),
            token_usage=token_usage,
            raw_response=data,
            success=True,
        )

    async def health_check(self) -> bool:
        """Verify Anthropic API connectivity."""
        if not self.is_enabled:
            return False
        try:
            client = await self._get_client()
            # Minimal request to check authentication
            response = await client.post(
                "/v1/messages",
                headers=self._build_headers(),
                json={
                    "model": "claude-3-haiku-20240307",
                    "messages": [{"role": "user", "content": "ping"}],
                    "max_tokens": 1,
                },
            )
            ok = response.status_code in (200, 429)  # 429 means key is valid
            if ok:
                self.health.record_success()
            return ok
        except Exception as e:
            self.health.record_failure(str(e))
            return False

    def supports_model(self, model: str) -> bool:
        return model.startswith("anthropic/")

    def get_available_models(self) -> list[str]:
        return list(self.SUPPORTED_MODELS)
