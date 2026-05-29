"""
Debugger Agent — analyzes errors and proposes targeted fixes.

Receives runtime errors, tracebacks, and test failures,
diagnoses the root cause, and generates SEARCH/REPLACE patches.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from relaycoder.agents.base import (
    BaseAgent, extract_code_blocks, extract_patches, parse_structured_response,
)
from relaycoder.core.state import AgentResult, AgentRole, ErrorRecord, TaskState
from relaycoder.utils.logger import get_logger
from relaycoder.utils.sanitizer import check_file_extension, validate_filename

if TYPE_CHECKING:
    from relaycoder.workspace.executor import CodeExecutor
    from relaycoder.workspace.file_manager import FileManager

logger = get_logger("debugger")


class DebuggerAgent(BaseAgent):
    """Analyzes errors and generates targeted fixes."""

    role = AgentRole.DEBUGGER

    def __init__(self, *args, file_manager=None, executor=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.file_manager: Optional["FileManager"] = file_manager
        self.executor: Optional["CodeExecutor"] = executor

    def get_system_prompt(self) -> str:
        return """You are a debugger. Analyze errors, find root causes, generate fixes.

PROCESS:
1. Read the error and traceback
2. Identify the root cause
3. Generate a targeted fix

PREFERRED OUTPUT FORMAT (JSON):
```json
{
  "explanation": "Root cause and fix description",
  "patches": [
    {"filename": "file.py", "search_text": "buggy code", "replace_text": "fixed code"}
  ],
  "new_files": []
}
```

FALLBACK FORMAT:
Use SEARCH/REPLACE patches:
<<<< PATCH filename.py
<<<< SEARCH
exact buggy code
====
corrected code
>>>> REPLACE

Prefer patches. Only use full code blocks for new files."""

    async def execute(self, state: TaskState) -> AgentResult:
        """Analyze errors and generate fixes."""
        unresolved = [e for e in state.known_errors if not e.resolved]

        if not unresolved and not state.next_recommended_action:
            logger.warning("debugger_no_errors", task_id=state.task_id)
            return AgentResult(
                success=True,
                output="No unresolved errors found.",
                next_action="continue_coding",
            )

        logger.info("debugger_execute", errors=len(unresolved), task_id=state.task_id)

        prompt = self._build_prompt(state, unresolved)
        messages = self.build_messages(prompt, state=state, step_description="Debug errors")

        result = await self.call_llm(messages, max_tokens=6000, temperature=0.05)

        if not result.success:
            return self._make_result(
                output=result.error or "Debugging failed",
                completion=result,
                errors=[result.error or "LLM call failed"],
                next_action="retry_debug",
            )

        files_modified, errors = [], []

        # Strategy 1: Try structured JSON parsing first
        structured = parse_structured_response(result.content)
        if structured:
            logger.info("structured_debug_parsed", patches=len(structured.patches))
            for patch in structured.patches:
                try:
                    if not self.file_manager or not self.file_manager.file_exists(patch.filename):
                        errors.append(f"Patch target not found: {patch.filename}")
                        continue
                    if patch.filename.endswith(".py") and self.executor:
                        existing = self.file_manager.read_file(patch.filename)
                        patched = existing.replace(patch.search_text, patch.replace_text, 1)
                        err = self.executor.validate_python_syntax(patched)
                        if err:
                            errors.append(f"Patch would create syntax error in {patch.filename}: {err}")
                            continue
                    success = self.file_manager.apply_patch(patch.filename, patch.search_text, patch.replace_text)
                    if success:
                        files_modified.append(patch.filename)
                        logger.info("json_debug_patch_applied", file=patch.filename)
                    else:
                        errors.append(f"Patch failed in {patch.filename}")
                except Exception as e:
                    errors.append(f"Patch error in {patch.filename}: {e}")

            for new_file in structured.new_files:
                try:
                    if new_file.filename.endswith(".py") and self.executor:
                        err = self.executor.validate_python_syntax(new_file.content)
                        if err:
                            errors.append(f"Syntax error in {new_file.filename}: {err}")
                            continue
                    if self.file_manager:
                        self.file_manager.write_file(new_file.filename, new_file.content)
                        files_modified.append(new_file.filename)
                except Exception as e:
                    errors.append(f"Failed to write {new_file.filename}: {e}")
        else:
            # Strategy 2: Fallback to regex
            logger.debug("fallback_debug_regex")

            patches = extract_patches(result.content)
            if patches and self.file_manager:
                for patch in patches:
                    filename = patch["filename"]
                    try:
                        if not self.file_manager.file_exists(filename):
                            errors.append(f"Patch target not found: {filename}")
                            continue
                        if filename.endswith(".py") and self.executor:
                            existing = self.file_manager.read_file(filename)
                            patched = existing.replace(patch["search"], patch["replace"], 1)
                            err = self.executor.validate_python_syntax(patched)
                            if err:
                                errors.append(f"Patch would create syntax error in {filename}: {err}")
                                continue
                        success = self.file_manager.apply_patch(filename, patch["search"], patch["replace"])
                        if success:
                            files_modified.append(filename)
                        else:
                            errors.append(f"Patch failed in {filename}")
                    except Exception as e:
                        errors.append(f"Patch error in {filename}: {e}")

            code_blocks = extract_code_blocks(result.content)
            if code_blocks and self.file_manager:
                for block in code_blocks:
                    filename = block.get("filename", "").strip()
                    content = block.get("content", "").strip()
                    lang = block.get("language", "")
                    if not filename or not content or filename in files_modified:
                        continue
                    try:
                        validate_filename(filename.split("/")[-1])
                        if not check_file_extension(filename):
                            continue
                    except ValueError as e:
                        errors.append(str(e))
                        continue
                    if (lang == "python" or filename.endswith(".py")) and self.executor:
                        err = self.executor.validate_python_syntax(content)
                        if err:
                            errors.append(f"Syntax error in fix for {filename}: {err}")
                            continue
                    if self.file_manager.file_exists(filename):
                        if not self.file_manager.has_changed(filename, content):
                            continue
                    try:
                        self.file_manager.write_file(filename, content)
                        files_modified.append(filename)
                    except Exception as e:
                        errors.append(f"Failed to write fix to {filename}: {e}")

        return self._make_result(
            output=result.content,
            completion=result,
            files_modified=files_modified,
            errors=errors,
            next_action="verify_fix" if files_modified else "escalate_error",
        )

    def _build_prompt(self, state: TaskState, unresolved: list[ErrorRecord]) -> str:
        parts = [
            f"PROJECT GOAL: {state.task_goal}",
            "\nERRORS TO FIX:",
        ]

        for err in unresolved[:5]:
            parts.append(f"\n--- Error: {err.error_type} ---")
            parts.append(f"Message: {err.message}")
            if err.traceback:
                parts.append(f"Traceback:\n{err.traceback[:1500]}")
            if err.file_path:
                parts.append(f"File: {err.file_path}, Line: {err.line_number}")

        # Only include files referenced by errors + a few recent ones
        if self.file_manager and state.current_files:
            error_files = {e.file_path for e in unresolved if e.file_path}
            parts.append("\nRELEVANT FILES:")
            shown = 0
            total_chars = 0
            for rel_path in state.current_files.keys():
                if shown >= 4 or total_chars >= 6000:
                    break
                if rel_path in error_files or shown < 2:
                    try:
                        content = self.file_manager.read_file(rel_path)
                        if len(content) < 3000:
                            parts.append(f"\n--- {rel_path} ---\n{content}")
                            shown += 1
                            total_chars += len(content)
                    except Exception:
                        pass

        parts.append("\nDiagnose the root cause and provide fixes (prefer SEARCH/REPLACE patches).")
        return "\n".join(parts)
