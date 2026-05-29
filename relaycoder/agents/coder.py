"""
Coder Agent — writes and modifies code.

Receives a specific step description and the current state,
generates code (new files or patches to existing files),
and saves them to the workspace.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Optional

from relaycoder.agents.base import (
    BaseAgent, extract_code_blocks, extract_patches, parse_structured_response,
)
from relaycoder.core.state import AgentResult, AgentRole, TaskState
from relaycoder.utils.logger import get_logger
from relaycoder.utils.sanitizer import check_file_extension, validate_filename

if TYPE_CHECKING:
    from relaycoder.workspace.file_manager import FileManager
    from relaycoder.workspace.executor import CodeExecutor

logger = get_logger("coder")


class CoderAgent(BaseAgent):
    """Writes and modifies code to implement task steps."""

    role = AgentRole.CODER

    def __init__(self, *args, file_manager=None, executor=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.file_manager: Optional["FileManager"] = file_manager
        self.executor: Optional["CodeExecutor"] = executor

    def get_system_prompt(self) -> str:
        return """You are a software engineer. Write correct, working code.

RULES:
- Write complete, working code — no placeholder comments
- Handle errors with proper exceptions
- Do not hallucinate libraries — use real imports only

PREFERRED OUTPUT FORMAT (JSON):
Return a JSON object with this structure:
```json
{
  "explanation": "brief description of changes",
  "patches": [
    {"filename": "path/to/file.py", "search_text": "exact old code", "replace_text": "new code"}
  ],
  "new_files": [
    {"filename": "path/to/new_file.py", "language": "python", "content": "full file content"}
  ]
}
```

FALLBACK FORMAT (if JSON is too complex):
For new files, use fenced code blocks: ```python filename.py
For existing files, use SEARCH/REPLACE patches:
<<<< PATCH path/to/filename.py
<<<< SEARCH
exact lines to find
====
replacement lines
>>>> REPLACE

Prefer patches over full rewrites when modifying existing code."""

    async def execute(self, state: TaskState) -> AgentResult:
        """Execute the current coding step."""
        current_step = state.current_step
        if not current_step and state.pending_tasks:
            step_desc = state.pending_tasks[0]
        elif current_step:
            step_desc = current_step.description
        else:
            step_desc = state.next_recommended_action or "Implement the task goal"

        logger.info("coder_execute", step=step_desc[:100], task_id=state.task_id)

        prompt = self._build_prompt(state, step_desc)
        messages = self.build_messages(prompt, state=state, step_description=step_desc)

        result = await self.call_llm(messages, max_tokens=6000, temperature=0.1)

        if not result.success:
            return self._make_result(
                output=result.error or "Code generation failed",
                completion=result,
                errors=[result.error or "LLM call failed"],
                next_action="retry_or_debug",
            )

        files_created, files_modified, errors = [], [], []

        # Strategy 1: Try structured JSON parsing first
        structured = parse_structured_response(result.content)
        if structured:
            logger.info("structured_response_parsed", patches=len(structured.patches), new_files=len(structured.new_files))

            # Apply patches from structured response
            for patch in structured.patches:
                try:
                    if not self.file_manager or not self.file_manager.file_exists(patch.filename):
                        errors.append(f"Patch target not found: {patch.filename}")
                        continue
                    success = self.file_manager.apply_patch(patch.filename, patch.search_text, patch.replace_text)
                    if success:
                        files_modified.append(patch.filename)
                        logger.info("json_patch_applied", file=patch.filename)
                    else:
                        errors.append(f"Patch search text not found in {patch.filename}")
                except Exception as e:
                    errors.append(f"Patch error in {patch.filename}: {e}")

            # Create new files from structured response
            for new_file in structured.new_files:
                try:
                    validate_filename(new_file.filename.split("/")[-1])
                    if not check_file_extension(new_file.filename):
                        continue
                    if new_file.filename.endswith(".py") and self.executor:
                        err = self.executor.validate_python_syntax(new_file.content)
                        if err:
                            errors.append(f"Syntax error in {new_file.filename}: {err}")
                            continue
                    if self.file_manager:
                        self.file_manager.write_file(new_file.filename, new_file.content)
                        files_created.append(new_file.filename)
                except Exception as e:
                    errors.append(f"Failed to write {new_file.filename}: {e}")

        else:
            # Strategy 2: Fallback to regex-based extraction
            logger.debug("fallback_regex_extraction")

            # Apply SEARCH/REPLACE patches
            patches = extract_patches(result.content)
            if patches and self.file_manager:
                for patch in patches:
                    filename = patch["filename"]
                    try:
                        if not self.file_manager.file_exists(filename):
                            errors.append(f"Patch target not found: {filename}")
                            continue
                        success = self.file_manager.apply_patch(filename, patch["search"], patch["replace"])
                        if success:
                            files_modified.append(filename)
                        else:
                            errors.append(f"Patch failed (search text not found) in {filename}")
                    except Exception as e:
                        errors.append(f"Patch error in {filename}: {e}")

            # Process full code blocks (for new files or fallback)
            code_blocks = extract_code_blocks(result.content)
            if code_blocks and self.file_manager:
                for block in code_blocks:
                    filename = block.get("filename", "").strip()
                    content = block.get("content", "").strip()
                    lang = block.get("language", "")

                    if not filename or not content:
                        continue
                    if filename in files_modified:
                        continue

                    try:
                        validate_filename(filename.split("/")[-1])
                        if not check_file_extension(filename):
                            continue
                    except ValueError as e:
                        errors.append(str(e))
                        continue

                    if lang == "python" or filename.endswith(".py"):
                        if self.executor:
                            err = self.executor.validate_python_syntax(content)
                            if err:
                                errors.append(f"Syntax error in {filename}: {err}")
                                continue

                    if self.file_manager.file_exists(filename):
                        if not self.file_manager.has_changed(filename, content):
                            continue

                    try:
                        existed = self.file_manager.file_exists(filename)
                        self.file_manager.write_file(filename, content)
                        if existed:
                            files_modified.append(filename)
                        else:
                            files_created.append(filename)
                    except Exception as e:
                        errors.append(f"Failed to write {filename}: {e}")

        return self._make_result(
            output=result.content,
            completion=result,
            files_created=files_created,
            files_modified=files_modified,
            errors=errors,
            next_action="review_code" if (files_created or files_modified) else "retry_coding",
        )

    def _build_prompt(self, state: TaskState, step_desc: str) -> str:
        parts = [
            f"PROJECT GOAL: {state.task_goal}",
            f"\nCURRENT TASK: {step_desc}",
        ]

        if state.completed_steps:
            completed = [s.description for s in state.completed_steps[-5:]]
            parts.append(f"\nCOMPLETED:\n" + "\n".join(f"  - {s}" for s in completed))

        if state.current_files:
            parts.append(f"\nEXISTING FILES:")
            for f in list(state.current_files.keys())[:20]:
                parts.append(f"  - {f}")

        # Include content of relevant existing files (compact)
        if self.file_manager and state.current_files:
            relevant = self._select_relevant_files(state, step_desc)
            if relevant:
                parts.append("\nFILE CONTENTS (use SEARCH/REPLACE patches to modify these):")
                for rel_path, content in relevant:
                    parts.append(f"\n--- {rel_path} ---\n{content}")

        if state.known_errors:
            unresolved = [e for e in state.known_errors if not e.resolved]
            if unresolved:
                parts.append("\nERRORS TO AVOID:")
                for e in unresolved[:3]:
                    parts.append(f"  - {e.error_type}: {e.message[:100]}")

        parts.append(f"\nImplement: {step_desc}")
        return "\n".join(parts)

    def _select_relevant_files(
        self, state: TaskState, step_desc: str
    ) -> list[tuple[str, str]]:
        """Select only files relevant to the current step, with size limits."""
        relevant = []
        step_lower = step_desc.lower()
        total_chars = 0
        max_total = 8000  # Cap total file content in prompt

        # Prioritize files whose names or folders are explicitly mentioned in the description
        candidates = []
        for rel_path in state.current_files.keys():
            basename = rel_path.split("/")[-1].split(".")[0].lower()
            if basename in step_lower or any(p in step_lower for p in rel_path.lower().split("/")):
                candidates.append((0, rel_path))  # high priority
            else:
                candidates.append((1, rel_path))  # lower priority

        candidates.sort(key=lambda x: x[0])

        for _, rel_path in candidates:
            if total_chars >= max_total:
                break
            try:
                content = self.file_manager.read_file(rel_path)
                # Only load if it matches description OR is highly relevant
                basename = rel_path.split("/")[-1].split(".")[0].lower()
                is_explicit = (rel_path in step_lower or basename in step_lower)
                if is_explicit or len(relevant) < 1:  # Only fall back to 1 baseline file if nothing matches
                    if len(content) < 4000 and total_chars + len(content) < max_total:
                        relevant.append((rel_path, content))
                        total_chars += len(content)
            except Exception:
                pass
        return relevant
