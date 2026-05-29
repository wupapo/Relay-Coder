# RelayCoder v1.5: The Interactive & Robust Engine

## Goal
Upgrade RelayCoder from an autonomous experimental framework into a highly reliable, interactive, and robust developer tool. This release focuses on two major pillars: **Interactive Ambiguity Resolution** and **Bulletproof Code Editing**.

---

## 1. Feature: "Grill Me" (Interactive Planning)

**Problem:** Agents often hallucinate or make incorrect assumptions when the user's initial prompt is ambiguous or lacks specific details (e.g., "Build a REST API" without specifying the database).
**Solution:** The PlannerAgent will generate targeted clarification questions at the end of its planning phase. If the user provides answers, the plan is refined. If the user skips, the agent proceeds autonomously with its best assumptions.

### Implementation Steps:
1. **Update `TaskState`:** Add `clarification_questions: list[str]` and `user_answers: dict[str, str]`.
2. **Modify `PlannerAgent` Prompt:** Instruct the Planner to append a `"questions_for_user": []` field in its JSON output. These questions must be specific, technical, and aimed at resolving ambiguity.
3. **Orchestration Pause (`RelayManager`):** 
   - After `_run_planning` completes, check if `questions_for_user` exists.
   - If yes, pause execution and prompt the user (CLI or UI).
   - If the user provides answers, feed them back into the Planner to refine the plan before passing to the Coder.
   - If the user skips or times out, proceed to Coder.
4. **Context Injection:** Add the `user_answers` into the `ContextAssembler` so the Coder, Debugger, and Reviewer are aware of the user's explicit preferences.

---

## 2. Feature: Bulletproof Editing (JSON-Schema Patching)

**Problem:** The current `<<<< PATCH` regex is fragile. If the LLM misses a bracket, formats whitespace poorly, or outputs markdown inside the block, the patch fails, causing the `CoderAgent` to silently fail or error out.
**Solution:** Migrate all code modifications to strict JSON Schema output. 

### Implementation Steps:
1. **Adopt Pydantic/Instructor:** Define strict Pydantic models for code changes.
    ```python
    class CodePatch(BaseModel):
        filename: str
        search_text: str
        replace_text: str

    class AgentResponse(BaseModel):
        explanation: str
        patches: list[CodePatch]
        new_files: list[dict[str, str]]
    ```
2. **Update `BaseAgent.call_llm`:** Pass the JSON schema to the provider (using OpenRouter/Anthropic tool calling or JSON mode) to force the LLM to return perfectly parsable JSON.
3. **Update `extract_patches`:** Replace the fragile regex with a simple `model_validate_json()` call.
4. **Benefit:** Eliminates 99% of parsing hallucinations and corrupted file writes.

---

## 3. Feature: Targeted Diff Reviews (Token Efficiency)

**Problem:** The `ReviewerAgent` currently reads up to 8,000 characters of the whole workspace on every review, which wastes tokens and dilutes focus.
**Solution:** The Reviewer should only see the exact lines of code that changed, just like a human reviewing a GitHub Pull Request.

### Implementation Steps:
1. **Update `WorkspaceTracker`:** Add a method `generate_unified_diff(old_hashes, new_hashes)` that computes a standard unified diff (using Python's `difflib`).
2. **Update `RelayManager`:** Before calling the `ReviewerAgent`, generate the diff of changes made by the Coder/Debugger.
3. **Modify `ReviewerAgent` Prompt:** Instead of passing full `FILE CONTENTS`, pass the unified diff and instruct the Reviewer to focus exclusively on the modified lines and their immediate context.

---

## 4. Key Points to Avoid Hallucinations

To ensure the new version does not regress into AI-tutorial logic or hallucinate APIs:

1. **Strict Context Boundaries:** Continue using `ContextAssembler`. Never pass the full chat history; only pass the `TaskState` and the compressed memory.
2. **Grounding in `FileManager`:** If the Planner or Coder hallucinates a file that doesn't exist, the `FileManager.apply_patch` must immediately return an error that is fed back into the `TaskState.known_errors` for the Debugger to fix.
3. **LSP/Syntax Hardening:** Expand `CodeExecutor.validate_python_syntax` to use `flake8` or `mypy` (if available in the environment) to catch hallucinated imports and undefined variables *before* they are committed to the workspace.

---

## Execution Plan
We will implement these sequentially, verifying stability after each:
1. **Phase 1:** Implement "Grill Me" in `PlannerAgent` and `RelayManager`.
2. **Phase 2:** Migrate to JSON-Schema Patching in `CoderAgent` and `DebuggerAgent`.
3. **Phase 3:** Implement Targeted Diff Reviews in `WorkspaceTracker` and `ReviewerAgent`.
