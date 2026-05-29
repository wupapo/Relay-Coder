"""
OpenRouter LLM provider.

Extracted from the original OpenRouterClient — implements the
LLMProvider interface with key rotation, rate-limit handling,
and model fallback chains.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Optional

import httpx

from relaycoder.config import ModelConfig
from relaycoder.core.state import CompletionResult, TokenUsageSnapshot
from relaycoder.providers.base import LLMProvider, ProviderStatus
from relaycoder.utils.logger import get_logger

logger = get_logger("provider.openrouter")


class _APIKeyState:
    """Tracks state for a single OpenRouter API key."""

    def __init__(self, key: str, index: int):
        self.key = key
        self.index = index
        self.total_tokens_used: int = 0
        self.total_requests: int = 0
        self.total_errors: int = 0
        self.rate_limited_until: float = 0.0
        self.last_used: float = 0.0
        self.is_disabled: bool = False

    @property
    def masked_key(self) -> str:
        if len(self.key) > 12:
            return self.key[:12] + "****"
        return "****"

    @property
    def is_rate_limited(self) -> bool:
        return time.time() < self.rate_limited_until

    def mark_rate_limited(self, retry_after: float = 60.0):
        self.rate_limited_until = time.time() + retry_after

    def mark_used(self, tokens: int = 0):
        self.total_tokens_used += tokens
        self.total_requests += 1
        self.last_used = time.time()

    def mark_error(self):
        self.total_errors += 1


class OpenRouterProvider(LLMProvider):
    """
    OpenRouter API provider with key rotation.

    Manages a pool of API keys, automatically rotating on rate limits
    or failures. Supports model fallback chains for resilience.
    """

    name = "openrouter"
    display_name = "OpenRouter"

    # Models accessible through OpenRouter (partial list for routing)
    KNOWN_PREFIXES = [
        "anthropic/", "google/", "meta-llama/", "openai/",
        "deepseek/", "mistralai/", "nvidia/", "tencent/",
        "cohere/", "qwen/", "microsoft/",
    ]

    def __init__(
        self,
        api_keys: list[str],
        base_url: str = "https://openrouter.ai/api/v1",
        app_name: str = "RelayCoder",
        max_retries: int = 3,
        retry_delay: float = 2.0,
        fallback_models: Optional[list[str]] = None,
    ):
        super().__init__()
        self.base_url = base_url
        self.app_name = app_name
        self.max_retries = max_retries
        self.retry_delay = retry_delay
        self.fallback_models = fallback_models or []

        self.keys: list[_APIKeyState] = [
            _APIKeyState(key=k, index=i)
            for i, k in enumerate(api_keys)
            if k.strip()
        ]
        self._current_key_index: int = 0
        self._client: Optional[httpx.AsyncClient] = None
        self._dry_run: bool = len(self.keys) == 0

        if self._dry_run:
            logger.warning("openrouter_dry_run", msg="No API keys. Dry-run mode.")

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

    def _get_next_key(self) -> Optional[_APIKeyState]:
        if not self.keys:
            return None
        for _ in range(len(self.keys)):
            key = self.keys[self._current_key_index]
            self._current_key_index = (self._current_key_index + 1) % len(self.keys)
            if not key.is_disabled and not key.is_rate_limited:
                return key
        available = [k for k in self.keys if not k.is_disabled]
        if available:
            return min(available, key=lambda k: k.rate_limited_until)
        return None

    def _build_headers(self, api_key: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://relaycoder.dev",
            "X-Title": self.app_name,
        }

    async def complete(
        self,
        messages: list[dict[str, str]],
        model: Optional[str] = None,
        max_tokens: int = 4096,
        temperature: float = 0.1,
        response_format: Optional[dict] = None,
    ) -> CompletionResult:
        """Send a chat completion with automatic key rotation and retries."""
        model = model or "anthropic/claude-sonnet-4"
        
        # Remap bare model names to OpenRouter prefixes
        remapped_model = self._remap_model(model)

        if self._dry_run:
            return self._dry_run_response(messages, remapped_model)

        # Build model fallback chain
        model_chain = [remapped_model]
        for fallback in self.fallback_models:
            remapped_fallback = self._remap_model(fallback) if fallback else None
            if remapped_fallback and remapped_fallback != remapped_model and remapped_fallback not in model_chain:
                model_chain.append(remapped_fallback)

        last_error = None
        retries = max(self.max_retries, 8) if ":free" in (model or "") else self.max_retries
        consecutive_429 = 0
        current_model = remapped_model

        for attempt in range(retries):
            key_state = self._get_next_key()
            if key_state is None:
                self.health.record_failure("No API keys available")
                return CompletionResult(success=False, error="No API keys available")

            # Wait if key is rate-limited
            if key_state.is_rate_limited:
                wait = key_state.rate_limited_until - time.time()
                if wait > 0:
                    logger.info("waiting_rate_limit", seconds=round(wait, 1), attempt=attempt + 1)
                    await asyncio.sleep(min(wait, 20))

            try:
                result = await self._make_request(
                    key_state, messages, current_model, max_tokens, temperature, response_format
                )
                if result.success:
                    key_state.mark_used(result.token_usage.total_tokens)
                    self.health.record_success(result.token_usage.total_tokens)
                    return result
                last_error = result.error

                # On rate-limit, try switching models after 2 consecutive 429s
                if "Rate limited" in (last_error or ""):
                    consecutive_429 += 1
                    self.health.record_failure(last_error, is_rate_limit=True)
                    if consecutive_429 >= 2 and len(model_chain) > 1:
                        model_chain.pop(0)
                        current_model = model_chain[0]
                        consecutive_429 = 0
                        logger.info(
                            "model_fallback",
                            from_model=model, to_model=current_model,
                            reason="rate_limit",
                        )
                else:
                    consecutive_429 = 0
                    self.health.record_failure(last_error)

                logger.info("request_retry", attempt=attempt + 1, model=current_model, error=last_error[:100])
            except Exception as e:
                last_error = str(e)
                key_state.mark_error()
                consecutive_429 = 0
                self.health.record_failure(last_error)
                logger.warning("request_exception", attempt=attempt + 1, error=last_error[:100])

            if attempt < retries - 1:
                delay = self.retry_delay * (2 ** min(attempt, 3))
                await asyncio.sleep(delay)

        return CompletionResult(success=False, error=f"Retries exhausted ({retries}): {last_error}", model=current_model)

    async def _make_request(self, key_state, messages, model, max_tokens, temperature, response_format):
        client = await self._get_client()
        payload: dict[str, Any] = {
            "model": model, "messages": messages,
            "max_tokens": max_tokens, "temperature": temperature,
        }
        if response_format:
            payload["response_format"] = response_format

        try:
            response = await client.post(
                "/chat/completions", headers=self._build_headers(key_state.key), json=payload
            )
        except httpx.TimeoutException:
            return CompletionResult(success=False, error="Request timed out", model=model)
        except httpx.ConnectError:
            return CompletionResult(success=False, error="Connection failed", model=model)

        if response.status_code == 429:
            retry_after = float(response.headers.get("retry-after", "10"))
            if ":free" in model:
                retry_after = min(retry_after, 15)
            key_state.mark_rate_limited(retry_after)
            try:
                err_body = response.json().get("error", {}).get("message", "")
            except Exception:
                err_body = ""
            logger.warning(
                "rate_limited", model=model, retry_after=retry_after,
                key=key_state.masked_key, detail=err_body[:200],
            )
            return CompletionResult(success=False, error=f"Rate limited ({retry_after}s): {err_body[:100]}", model=model)
        if response.status_code == 401:
            key_state.is_disabled = True
            logger.error("api_key_invalid", key=key_state.masked_key)
            return CompletionResult(success=False, error="API key invalid", model=model)
        if response.status_code != 200:
            try:
                err_body = response.json().get("error", {}).get("message", "")
            except Exception:
                err_body = response.text[:200]
            logger.error("api_error", status=response.status_code, detail=err_body[:200])
            return CompletionResult(success=False, error=f"HTTP {response.status_code}: {err_body[:100]}", model=model)

        try:
            return self._parse_response(response.json(), model)
        except Exception as e:
            return CompletionResult(success=False, error=f"Parse error: {e}", model=model)

    def _parse_response(self, data: dict[str, Any], model: str) -> CompletionResult:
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
            estimated_cost=usage.get("cost", 0.0),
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

    def _dry_run_response(self, messages, model) -> CompletionResult:
        """Generate context-aware simulated responses for dry-run mode."""
        import json as _json
        system = messages[0].get("content", "") if messages and messages[0].get("role") == "system" else ""
        last_msg = messages[-1].get("content", "") if messages else ""

        if "task planner" in system.lower() or "goal_summary" in system.lower():
            content = _json.dumps({
                "goal_summary": "Dry-run simulated plan",
                "steps": [
                    "Create the main project file with basic structure",
                    "Implement core functionality",
                    "Add error handling and edge cases",
                    "Write a basic test to verify the output",
                ],
                "estimated_files": ["main.py", "test_main.py"],
                "tech_notes": "[DRY RUN] This is a simulated plan for testing."
            })
        elif "software engineer" in system.lower() or "code" in system.lower():
            content = (
                "[DRY RUN] Implementing the requested step.\n\n"
                "```python main.py\n"
                "# [DRY RUN] Simulated code\n"
                "def main():\n"
                "    print('Hello from RelayCoder dry-run!')\n\n"
                "if __name__ == '__main__':\n"
                "    main()\n"
                "```\n"
            )
        elif "reviewer" in system.lower() or "review" in system.lower():
            content = _json.dumps({
                "passed": True,
                "score": 85,
                "summary": "[DRY RUN] Simulated review - code passes basic checks.",
                "issues": [],
                "security_flags": [],
                "hallucination_flags": [],
                "suggestions": ["Add more tests in production use."]
            })
        elif "debugger" in system.lower() or "debug" in system.lower():
            content = (
                "Root Cause: [DRY RUN] Simulated debug analysis.\n"
                "Fix: No real fix needed in dry-run mode.\n"
            )
        else:
            content = f"[DRY RUN] Simulated response for model={model}.\nInput: {last_msg[:200]}"

        prompt_tokens = sum(len(m.get("content", "")) // 4 for m in messages)
        completion_tokens = len(content) // 4
        return CompletionResult(
            content=content, model=model, finish_reason="stop",
            token_usage=TokenUsageSnapshot(
                prompt_tokens=prompt_tokens, completion_tokens=completion_tokens,
                total_tokens=prompt_tokens + completion_tokens,
                model=model, context_window=ModelConfig.get_context_window(model),
            ),
            success=True,
        )

    async def health_check(self) -> bool:
        """Verify connectivity by making a minimal request."""
        if self._dry_run:
            return True
        key_state = self._get_next_key()
        if key_state is None:
            return False
        try:
            client = await self._get_client()
            response = await client.get(
                "/models",
                headers=self._build_headers(key_state.key),
            )
            ok = response.status_code == 200
            if ok:
                self.health.record_success()
            else:
                self.health.record_failure(f"Health check HTTP {response.status_code}")
            return ok
        except Exception as e:
            self.health.record_failure(str(e))
            return False

    # Map bare provider model names → OpenRouter-prefixed equivalents
    _MODEL_REMAP: dict[str, str] = {
        # Groq bare names → OpenRouter paths
        "llama-3.3-70b-versatile": "meta-llama/llama-3.3-70b-instruct",
        "llama-3.1-8b-instant": "meta-llama/llama-3.1-8b-instruct",
        "llama-3.1-70b-versatile": "meta-llama/llama-3.1-70b-instruct",
        # Mistral bare names
        "codestral-latest": "mistralai/codestral-2501",
        "codestral-2508": "mistralai/codestral-2501",
        "mistral-large-latest": "mistralai/mistral-large",
        # Gemini bare names
        "gemini-2.5-pro": "google/gemini-2.5-pro",
        "gemini-2.5-flash-lite": "google/gemini-2.5-flash",
        "gemini-2.5-flash": "google/gemini-2.5-flash",
        "gemini-2.0-flash": "google/gemini-2.0-flash-001",
        # Cohere bare names
        "command-a-03-2025": "cohere/command-a-03-2025",
        "command-r-plus-08-2024": "cohere/command-r-plus-08-2024",
        "command-r-08-2024": "cohere/command-r-08-2024",
        "command-r7b-12-2024": "cohere/command-r7b-12-2024",
    }

    def _remap_model(self, model: str) -> str:
        """Remap bare provider model names to OpenRouter-compatible names."""
        return self._MODEL_REMAP.get(model, model)

    def supports_model(self, model: str) -> bool:
        """OpenRouter is a universal aggregator — it accepts any model."""
        return True

    def get_available_models(self) -> list[str]:
        """Return commonly used models available through OpenRouter."""
        return [
            "anthropic/claude-sonnet-4",
            "anthropic/claude-3.5-sonnet",
            "google/gemini-2.5-flash",
            "google/gemini-2.0-flash-001",
            "meta-llama/llama-3.1-70b-instruct",
            "meta-llama/llama-3.1-8b-instruct",
            "openai/gpt-4o",
            "openai/gpt-4o-mini",
            "deepseek/deepseek-chat",
            "deepseek/deepseek-coder",
        ]

    @property
    def is_dry_run(self) -> bool:
        return self._dry_run

    def get_key_stats(self) -> list[dict[str, Any]]:
        return [
            {
                "index": k.index, "masked_key": k.masked_key,
                "tokens": k.total_tokens_used, "requests": k.total_requests,
                "errors": k.total_errors, "rate_limited": k.is_rate_limited,
                "disabled": k.is_disabled,
            }
            for k in self.keys
        ]
