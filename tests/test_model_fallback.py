import pytest
from typing import Optional
from relaycoder.agents.base import BaseAgent
from relaycoder.core.state import AgentRole, CompletionResult, TaskState, TokenUsageSnapshot
from relaycoder.core.token_tracker import TokenTracker

class MockProviderManager:
    def __init__(self):
        self.calls = []

    async def complete(
        self,
        messages: list[dict[str, str]],
        model: Optional[str] = None,
        max_tokens: int = 4096,
        temperature: float = 0.1,
        response_format: Optional[dict] = None,
    ) -> CompletionResult:
        self.calls.append(model)
        if model == "failing-model":
            return CompletionResult(success=False, error="API error on failing-model", model=model)
        elif model == "fallback-model":
            return CompletionResult(
                success=True,
                content="Fallback success response",
                model=model,
                token_usage=TokenUsageSnapshot(prompt_tokens=10, completion_tokens=10, total_tokens=20)
            )
        return CompletionResult(success=False, error="Unknown model", model=model)

class MockModelRouter:
    def __init__(self):
        self.failures = []
        self.successes = []

    def record_failure(self, model: str):
        self.failures.append(model)

    def record_success(self, model: str):
        self.successes.append(model)

class DummyAgent(BaseAgent):
    role = AgentRole.CODER
    def get_system_prompt(self) -> str:
        return "Dummy prompt"
    async def execute(self, state: TaskState):
        return None

@pytest.mark.asyncio
async def test_agent_model_fallback():
    client = MockProviderManager()
    model_router = MockModelRouter()
    tracker = TokenTracker(threshold_pct=80)

    agent = DummyAgent(
        client=client,
        token_tracker=tracker,
        model="failing-model",
        fallback_models=["fallback-model"],
        model_router=model_router,
    )

    result = await agent.call_llm(messages=[{"role": "user", "content": "Hello"}])

    assert result.success is True
    assert result.content == "Fallback success response"
    assert agent.model == "fallback-model"
    assert "failing-model" in model_router.failures
    assert "fallback-model" in model_router.successes
    assert client.calls == ["failing-model", "fallback-model"]
