"""
Base agent abstract class.

All agents (Planner, Coder, Debugger, Reviewer) extend BaseAgent.
Agents receive structured TaskState instead of raw message history.
"""

from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Optional, Any

from pydantic import BaseModel, Field

from relaycoder.core.state import (
    AgentResult,
    AgentRole,
    CompletionResult,
    HandoffReason,
    TaskState,
    TokenUsageSnapshot,
)
from relaycoder.utils.logger import get_logger
from relaycoder.utils.sanitizer import sanitize_llm_output

if TYPE_CHECKING:
    from relaycoder.core.context_assembler import ContextAssembler
    from relaycoder.core.token_tracker import TokenTracker

logger = get_logger("base_agent")


# ── Pydantic models for structured LLM output ──

class CodePatch(BaseModel):
    """A single SEARCH/REPLACE patch."""
    filename: str
    search_text: str
    replace_text: str


class NewFile(BaseModel):
    """A new file to create."""
    filename: str
    language: str = ""
    content: str


class AgentCodeResponse(BaseModel):
    """Structured response from Coder/Debugger agents."""
    explanation: str = ""
    patches: list[CodePatch] = Field(default_factory=list)
    new_files: list[NewFile] = Field(default_factory=list)


def extract_code_blocks(text: str) -> list[dict[str, str]]:
    """
    Extract fenced code blocks from LLM output.

    Returns list of {"language": ..., "filename": ..., "content": ...}
    """
    blocks = []

    # Pattern: ```language filename\n...content...\n```
    pattern = re.compile(
        r"```(?P<lang>\w+)?(?:\s+(?P<filename>[^\n]+))?\n(?P<content>.*?)```",
        re.DOTALL,
    )

    for match in pattern.finditer(text):
        lang = (match.group("lang") or "").strip()
        filename = (match.group("filename") or "").strip()
        content = match.group("content")

        # Validate filename extracted from the fence opening line
        if filename:
            has_invalid_chars = any(c in filename for c in "()={};<>!\"'")
            is_code_keyword = any(
                filename.strip().lower().startswith(kw)
                for kw in ["import ", "from ", "const ", "let ", "var ", "function ", "def ", "class ", "body ", "html "]
            )
            if has_invalid_chars or is_code_keyword or " " in filename or filename.strip() in ["{", "}"]:
                filename = ""

        # Sometimes filename appears in the first line of content
        if not filename and content:
            first_line = content.split("\n")[0].strip()
            if "." in first_line and len(first_line) < 100 and "/" not in first_line[:1]:
                # Looks like a filename comment
                potential = first_line.lstrip("#").lstrip("//").strip()
                if "." in potential:
                    filename = potential
                    content = "\n".join(content.split("\n")[1:])

        blocks.append({
            "language": lang,
            "filename": filename,
            "content": content,
        })

    return blocks


def extract_patches(text: str) -> list[dict[str, str]]:
    """
    Extract SEARCH/REPLACE patch blocks from LLM output.

    Expected format:
    <<<< PATCH filename.py
    <<<< SEARCH
    old code to find
    ====
    new replacement code
    >>>> REPLACE

    Returns list of {"filename": ..., "search": ..., "replace": ...}
    """
    patches = []
    # Match PATCH blocks
    patch_pattern = re.compile(
        r"<<<<\s*PATCH\s+(?P<filename>[^\n]+)\n"
        r"<<<<\s*SEARCH\n(?P<search>.*?)\n====\n(?P<replace>.*?)\n>>>>\s*REPLACE",
        re.DOTALL,
    )
    for match in patch_pattern.finditer(text):
        patches.append({
            "filename": match.group("filename").strip(),
            "search": match.group("search"),
            "replace": match.group("replace"),
        })
    return patches


def parse_structured_response(text: str) -> Optional[AgentCodeResponse]:
    """
    Try to parse structured JSON from LLM output into AgentCodeResponse.

    JSON-first: attempts to find and parse a JSON block matching the
    AgentCodeResponse schema. Returns None if no valid JSON found,
    letting callers fall back to regex-based extraction.
    """
    # Try to find JSON in the response (may be wrapped in markdown)
    json_match = re.search(r"```json\s*\n(.*?)```", text, re.DOTALL)
    if json_match:
        raw = json_match.group(1).strip()
    else:
        # Try bare JSON object
        json_match = re.search(r"\{.*\}", text, re.DOTALL)
        if json_match:
            raw = json_match.group()
        else:
            return None

    try:
        return AgentCodeResponse.model_validate_json(raw)
    except Exception:
        # Try parsing as dict first
        try:
            data = json.loads(raw)
            return AgentCodeResponse.model_validate(data)
        except Exception:
            return None

class BaseAgent(ABC):
    """Abstract base for all RelayCoder agents."""

    role: AgentRole = AgentRole.CODER

    def __init__(
        self,
        client,  # ProviderManager or any object with complete()
        token_tracker: "TokenTracker",
        model: Optional[str] = None,
        agent_id: Optional[str] = None,
        context_assembler: Optional["ContextAssembler"] = None,
        fallback_models: Optional[list[str]] = None,
        model_router: Optional[Any] = None,
    ):
        from relaycoder.config import get_settings
        self.client = client
        self.token_tracker = token_tracker
        self.model = model or get_settings().default_model
        self.agent_id = agent_id or f"{self.role.value}_0"
        self.context_assembler = context_assembler
        self.fallback_models = fallback_models or []
        self.model_router = model_router

    @abstractmethod
    def get_system_prompt(self) -> str:
        """Return the system prompt for this agent."""
        ...

    @abstractmethod
    async def execute(self, state: TaskState) -> AgentResult:
        """
        Execute the agent's task given the current state.

        Args:
            state: Current task state with goal, steps, files, errors

        Returns:
            AgentResult with outputs and any handoff signals
        """
        ...

    async def call_llm(
        self,
        messages: list[dict[str, str]],
        max_tokens: int = 4096,
        temperature: float = 0.1,
        response_format: Optional[dict] = None,
    ) -> CompletionResult:
        """
        Call the LLM, tracking token usage.

        Checks threshold BEFORE sending and signals handoff if needed.
        """
        # Pre-flight token estimate
        estimated = self.token_tracker.estimate_messages_tokens(messages)
        current_usage = self.token_tracker.get_agent_usage(self.agent_id)

        if self.token_tracker.should_handoff(
            self.agent_id, self.model, additional_tokens=estimated
        ):
            logger.warning(
                "pre_request_threshold_exceeded",
                agent=self.agent_id,
                current=current_usage,
                estimated_next=estimated,
            )

        result = await self.client.complete(
            messages=messages,
            model=self.model,
            max_tokens=max_tokens,
            temperature=temperature,
            response_format=response_format,
        )

        if not result.success:
            logger.warning(
                "model_failed_trying_fallbacks",
                failed_model=self.model,
                error=result.error,
                fallbacks=self.fallback_models,
            )
            if self.model_router:
                self.model_router.record_failure(self.model)

            for fallback_model in self.fallback_models:
                logger.info("trying_fallback_model", model=fallback_model)
                fallback_result = await self.client.complete(
                    messages=messages,
                    model=fallback_model,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    response_format=response_format,
                )
                if fallback_result.success:
                    logger.info(
                        "fallback_model_success",
                        original_model=self.model,
                        new_model=fallback_model,
                    )
                    if self.model_router:
                        self.model_router.record_success(fallback_model)
                    self.model = fallback_model  # update active model
                    result = fallback_result
                    break
                else:
                    logger.warning(
                        "fallback_model_failed",
                        model=fallback_model,
                        error=fallback_result.error,
                    )
                    if self.model_router:
                        self.model_router.record_failure(fallback_model)
        else:
            if self.model_router:
                self.model_router.record_success(self.model)

        if result.success and result.token_usage:
            self.token_tracker.record_usage(result.token_usage, self.agent_id)

        return result

    def _get_style_guidelines(self) -> str:
        """Get code generation style constraints based on configuration."""
        from relaycoder.config import get_settings
        style = get_settings().generation_style

        if style == "minimal":
            return (
                "\n\n[STYLE: MINIMAL] "
                "Write concise production code. No comments except for non-obvious logic. "
                "No verbose docstrings."
            )
        elif style == "verbose":
            return (
                "\n\n[STYLE: VERBOSE] "
                "Write educational comments and detailed documentation."
            )
        else:  # balanced
            return (
                "\n\n[STYLE: BALANCED] "
                "Write clean code. Short useful comments only where logic is non-obvious. "
                "Minimal docstrings."
            )

    def build_messages(
        self,
        user_content: str,
        include_system: bool = True,
        state: Optional[TaskState] = None,
        step_description: str = "",
    ) -> list[dict[str, str]]:
        """
        Build message list with system prompt, style, memory, and skills.

        Integrates:
          - Base system prompt (agent-specific)
          - Style guidelines
          - Engineering memory (via ContextAssembler)
          - Skills context (via ContextAssembler)
        """
        messages = []
        if include_system:
            system_parts = [self.get_system_prompt(), self._get_style_guidelines()]

            # Inject engineering memory + skills via context assembler
            if self.context_assembler and state:
                assembled = self.context_assembler.assemble(
                    agent_role=self.role,
                    state=state,
                    step_description=step_description,
                )
                if assembled:
                    system_parts.append(assembled)

            messages.append({"role": "system", "content": "\n".join(system_parts)})
        messages.append({"role": "user", "content": user_content})
        return messages

    def needs_handoff(self) -> bool:
        """Check if this agent has hit its token threshold."""
        return self.token_tracker.should_handoff(self.agent_id, self.model)

    async def generate_handoff_summary(self, state: TaskState) -> str:
        """Generate a compressed handoff summary for the next agent."""
        return state.get_compressed_summary()

    def _make_result(
        self,
        output: str,
        completion: CompletionResult,
        files_created: Optional[list[str]] = None,
        files_modified: Optional[list[str]] = None,
        errors: Optional[list[str]] = None,
        plan_steps: Optional[list[str]] = None,
        next_action: str = "",
        handoff_needed: bool = False,
        handoff_reason: Optional[HandoffReason] = None,
    ) -> AgentResult:
        """Helper to build a standard AgentResult."""
        return AgentResult(
            success=completion.success,
            output=sanitize_llm_output(output),
            token_usage=completion.token_usage or TokenUsageSnapshot(),
            files_created=files_created or [],
            files_modified=files_modified or [],
            errors=errors or [],
            plan_steps=plan_steps or [],
            next_action=next_action,
            handoff_needed=handoff_needed or self.needs_handoff(),
            handoff_reason=handoff_reason,
        )
