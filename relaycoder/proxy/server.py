"""
RelayCoder OpenAI-Compatible Proxy Server.

Exposes ProviderManager (Groq + Gemini + Cohere + SambaNova + GitHub Models +
Cerebras + ...) as a single OpenAI-format endpoint at /v1/chat/completions.
External agent frameworks (opencode.ai, aider, etc.) talk to this server
as if it were OpenAI, while RelayCoder handles the multi-provider routing,
health tracking, and fallback chain underneath.

Endpoints:
  GET  /v1/models               — list every model any registered provider supports
  POST /v1/chat/completions     — OpenAI-format chat completion request
  GET  /health                  — liveness probe
  GET  /providers               — per-provider health snapshot (RelayCoder-specific)

Run with:
  relaycoder serve --port 8000
  # or
  python -m relaycoder.proxy --port 8000
"""

from __future__ import annotations

import time
import uuid
from typing import Any, Optional

try:
    from fastapi import FastAPI, HTTPException, Request
    from fastapi.responses import JSONResponse, StreamingResponse
    from pydantic import BaseModel, Field
except ImportError as e:
    raise RuntimeError(
        "FastAPI is required for the proxy. Install with: pip install fastapi uvicorn"
    ) from e

import json

import os

from relaycoder.config import get_settings
from relaycoder.core.relay_manager import _build_provider_manager
from relaycoder.utils.logger import get_logger

logger = get_logger("proxy")

# Hard ceiling on max_tokens forwarded to providers.
# Most free-tier providers reject requests asking for >8k output.
# Real coding tasks emit hundreds-to-low-thousands of tokens; agentic
# clients (opencode, aider) often send 32000 as an "ask for everything"
# default which exceeds free-tier per-call budgets.
# Override via env: RELAYCODER_MAX_OUTPUT_TOKENS=8192
PROXY_MAX_OUTPUT_TOKENS = int(os.environ.get("RELAYCODER_MAX_OUTPUT_TOKENS", "4096"))


# ── OpenAI-compatible request/response schemas ─────────────────────────────

class ChatMessage(BaseModel):
    role: str
    content: str


class ChatCompletionRequest(BaseModel):
    model: str
    messages: list[ChatMessage]
    max_tokens: Optional[int] = Field(default=2048, ge=1, le=200_000)
    temperature: Optional[float] = Field(default=0.7, ge=0.0, le=2.0)
    top_p: Optional[float] = None
    stream: Optional[bool] = False
    response_format: Optional[dict] = None
    # opencode.ai / aider may send tools, tool_choice, etc.
    # We don't yet propagate them; the proxy returns prose-only.
    tools: Optional[list[dict]] = None
    tool_choice: Optional[Any] = None


# ── App + global state ────────────────────────────────────────────────────

def create_app() -> FastAPI:
    """Build the FastAPI app with a fresh ProviderManager bound to current settings."""
    app = FastAPI(
        title="RelayCoder Proxy",
        description="OpenAI-compatible HTTP front-end for RelayCoder's multi-provider chain.",
        version="0.1.0",
    )
    settings = get_settings()
    provider_manager, registered = _build_provider_manager(settings)
    app.state.provider_manager = provider_manager
    app.state.registered = registered
    logger.info("proxy_app_built", providers=sorted(registered))

    # ── Liveness ─────────────────────────────────────────────────────────
    @app.get("/health")
    async def health():
        return {"status": "ok", "providers": sorted(app.state.registered)}

    # ── Provider snapshot (RelayCoder-specific) ──────────────────────────
    @app.get("/providers")
    async def providers():
        return {"providers": app.state.provider_manager.get_all_status()}

    # ── OpenAI: list models ──────────────────────────────────────────────
    @app.get("/v1/models")
    async def list_models():
        """Return the union of every registered provider's supported models."""
        seen: dict[str, dict] = {}
        for _, prov in app.state.provider_manager._providers:
            if not getattr(prov, "is_enabled", True):
                continue
            for m in prov.get_available_models():
                if m not in seen:
                    seen[m] = {
                        "id": m,
                        "object": "model",
                        "created": int(time.time()),
                        "owned_by": prov.name,
                    }
        return {"object": "list", "data": list(seen.values())}

    # ── OpenAI: chat completion ──────────────────────────────────────────
    @app.post("/v1/chat/completions")
    async def chat_completion(req: ChatCompletionRequest, request: Request):
        messages = [{"role": m.role, "content": m.content} for m in req.messages]

        # Clamp max_tokens: free-tier providers reject huge output requests.
        # opencode/aider often send 32000 as a default ceiling.
        requested_max = req.max_tokens or 2048
        clamped_max = min(requested_max, PROXY_MAX_OUTPUT_TOKENS)
        if clamped_max < requested_max:
            logger.info(
                "max_tokens_clamped",
                requested=requested_max,
                clamped=clamped_max,
                model=req.model,
            )

        logger.info(
            "proxy_request",
            model=req.model,
            n_messages=len(messages),
            max_tokens=clamped_max,
            stream=bool(req.stream),
        )

        result = await app.state.provider_manager.complete(
            messages=messages,
            model=req.model,
            max_tokens=clamped_max,
            temperature=req.temperature if req.temperature is not None else 0.7,
            response_format=req.response_format,
        )

        chat_id = f"chatcmpl-relay-{uuid.uuid4().hex[:16]}"
        created = int(time.time())
        used_model = result.model or req.model

        # ── Streaming branch ─────────────────────────────────────────
        # opencode.ai / aider / continue all send stream=true. RelayCoder's
        # underlying providers return the full response (not real streaming),
        # so we emit it as a single chunk wrapped in OpenAI SSE format.
        # This satisfies any OpenAI-compatible client; latency is identical
        # to non-streaming because we wait for the full response anyway.
        if req.stream:
            if not result.success:
                async def err_gen():
                    err_payload = {
                        "error": {
                            "message": result.error or "All providers failed",
                            "type": "provider_chain_exhausted",
                            "code": "no_provider_available",
                        }
                    }
                    yield f"data: {json.dumps(err_payload)}\n\n"
                    yield "data: [DONE]\n\n"
                return StreamingResponse(err_gen(), media_type="text/event-stream", status_code=502)

            full_content = result.content or ""

            async def event_gen():
                # Chunk 1 — role + first content
                first = {
                    "id": chat_id,
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": used_model,
                    "choices": [{
                        "index": 0,
                        "delta": {"role": "assistant", "content": full_content},
                        "finish_reason": None,
                    }],
                }
                yield f"data: {json.dumps(first)}\n\n"

                # Chunk 2 — finish marker
                final = {
                    "id": chat_id,
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": used_model,
                    "choices": [{
                        "index": 0,
                        "delta": {},
                        "finish_reason": result.finish_reason or "stop",
                    }],
                }
                yield f"data: {json.dumps(final)}\n\n"
                yield "data: [DONE]\n\n"

            return StreamingResponse(
                event_gen(),
                media_type="text/event-stream",
                headers={
                    "Cache-Control": "no-cache",
                    "X-Accel-Buffering": "no",  # disable nginx-style buffering
                },
            )

        # ── Non-streaming branch ─────────────────────────────────────
        if not result.success:
            logger.warning("proxy_request_failed", model=req.model, error=result.error)
            return JSONResponse(
                status_code=502,
                content={
                    "error": {
                        "message": result.error or "All providers failed",
                        "type": "provider_chain_exhausted",
                        "code": "no_provider_available",
                    }
                },
            )

        usage = result.token_usage
        prompt_tokens = usage.prompt_tokens if usage else 0
        completion_tokens = usage.completion_tokens if usage else 0
        total_tokens = usage.total_tokens if usage else 0

        logger.info(
            "proxy_request_ok",
            model=used_model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )

        return {
            "id": chat_id,
            "object": "chat.completion",
            "created": created,
            "model": used_model,
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": result.content or ""},
                "finish_reason": result.finish_reason or "stop",
            }],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": total_tokens,
            },
        }

    # ── Shutdown: close all providers cleanly ────────────────────────────
    @app.on_event("shutdown")
    async def on_shutdown():
        try:
            await app.state.provider_manager.close_all()
            logger.info("proxy_shutdown_clean")
        except Exception as e:
            logger.warning("proxy_shutdown_error", error=str(e))

    return app


def run(host: str = "127.0.0.1", port: int = 8000, log_level: str = "info"):
    """Launch the server with uvicorn."""
    try:
        import uvicorn
    except ImportError as e:
        raise RuntimeError(
            "uvicorn is required to run the proxy. Install: pip install uvicorn"
        ) from e

    app = create_app()
    uvicorn.run(app, host=host, port=port, log_level=log_level)


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--log-level", default="info")
    args = p.parse_args()
    run(host=args.host, port=args.port, log_level=args.log_level)
