"""
Relay Manager — the orchestration brain of RelayCoder v2.

Responsibilities:
- Routes tasks to the right agent via model routing
- Uses provider-agnostic ProviderManager for LLM requests
- Injects skill context into agent prompts
- Maintains engineering memory across sessions
- Monitors token usage and triggers handoffs
- Tracks workspace diffs for efficient checkpointing
- Prevents duplicated work through diff-based writes
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from uuid import uuid4

from relaycoder.agents.coder import CoderAgent
from relaycoder.agents.debugger import DebuggerAgent
from relaycoder.agents.planner import PlannerAgent
from relaycoder.agents.reviewer import ReviewerAgent
from relaycoder.config import Settings, get_settings
from relaycoder.core.state import (
    AgentHandoff,
    AgentRole,
    HandoffReason,
    StepResult,
    StepStatus,
    TaskState,
    TaskStatus,
    TokenUsageSnapshot,
)
from relaycoder.core.context_assembler import ContextAssembler
from relaycoder.core.token_tracker import ThresholdLevel, TokenTracker
from relaycoder.engineering.memory_manager import EngineeringMemory
from relaycoder.engineering.workspace_tracker import WorkspaceTracker
from relaycoder.memory.sqlite_store import SQLiteStore
from relaycoder.memory.store import MemoryStore
from relaycoder.providers.model_router import ModelRouter
from relaycoder.providers.provider_manager import ProviderManager
from relaycoder.skills.loader import SkillLoader
from relaycoder.skills.registry import SkillRegistry
from relaycoder.utils.logger import get_logger
from relaycoder.workspace.checkpoint import CheckpointManager
from relaycoder.workspace.executor import CodeExecutor
from relaycoder.workspace.file_manager import FileManager

logger = get_logger("relay_manager")


def _build_provider_manager(settings: Settings) -> tuple[ProviderManager, set[str]]:
    """
    Build a ProviderManager with multi-provider priority ordering.

    Priority (lower = tried first for matching models):
      1.  Groq           — fast triage, debug, validation
      2.  Gemini         — planning, review, large context
      3.  Mistral        — code generation, patching
      4.  Cohere         — summaries, compression, structured output
      5.  Anthropic      — premium fallback (if key provided)
      6.  OpenAI         — premium fallback (if key provided)
      7.  Cerebras       — ultra-fast Llama/Qwen (free tier)
      8.  SambaNova      — Llama/DeepSeek/Qwen (free tier)
      9.  GitHub Models  — multi-vendor via GitHub PAT (free quota)
      10. Hugging Face   — community models via unified router (free tier)
      20. Ollama         — local models (no key needed; requires daemon)
      90. OpenRouter     — aggregator fallback (last resort)
      95. OpenCode       — MiniMax last resort

    Returns:
        (ProviderManager, set of registered provider names)
    """
    pm = ProviderManager()
    registered: set[str] = set()

    # ── Primary providers (fast/specialized) ──

    # 1. Groq — ultra-low latency
    if settings.groq_api_key.strip():
        from relaycoder.providers.groq import GroqProvider
        groq = GroqProvider(
            api_key=settings.groq_api_key,
            max_retries=settings.max_retries,
            retry_delay=settings.retry_delay,
        )
        pm.register_provider(groq, priority=1)
        registered.add("groq")

    # 2. Gemini — large context, planning
    if settings.gemini_api_key.strip():
        from relaycoder.providers.gemini import GeminiProvider
        gemini = GeminiProvider(
            api_key=settings.gemini_api_key,
            max_retries=settings.max_retries,
            retry_delay=settings.retry_delay,
        )
        pm.register_provider(gemini, priority=2)
        registered.add("gemini")

    # 3. Mistral — code generation
    if settings.mistral_api_key.strip():
        from relaycoder.providers.mistral import MistralProvider
        mistral = MistralProvider(
            api_key=settings.mistral_api_key,
            max_retries=settings.max_retries,
            retry_delay=settings.retry_delay,
        )
        pm.register_provider(mistral, priority=3)
        registered.add("mistral")

    # 4. Cohere — summaries, compression
    if settings.cohere_api_key.strip():
        from relaycoder.providers.cohere import CohereProvider
        cohere = CohereProvider(
            api_key=settings.cohere_api_key,
            max_retries=settings.max_retries,
            retry_delay=settings.retry_delay,
        )
        pm.register_provider(cohere, priority=4)
        registered.add("cohere")

    # ── Premium fallbacks ──

    # 5. Anthropic (direct)
    if settings.anthropic_api_key.strip():
        from relaycoder.providers.anthropic import AnthropicProvider
        anthropic = AnthropicProvider(
            api_key=settings.anthropic_api_key,
            base_url=settings.anthropic_base_url,
            max_retries=settings.max_retries,
            retry_delay=settings.retry_delay,
        )
        pm.register_provider(anthropic, priority=5)
        registered.add("anthropic")

    # 6. OpenAI (direct)
    if settings.openai_api_key.strip():
        from relaycoder.providers.openai_compat import OpenAICompatProvider
        openai_prov = OpenAICompatProvider(
            api_key=settings.openai_api_key,
            base_url=settings.openai_base_url,
            provider_name="openai",
            provider_display_name="OpenAI",
            supported_models=[
                "openai/gpt-4o", "openai/gpt-4o-mini", "openai/gpt-4-turbo",
            ],
            model_prefix="openai/",
            max_retries=settings.max_retries,
            retry_delay=settings.retry_delay,
        )
        pm.register_provider(openai_prov, priority=6)
        registered.add("openai")

    # ── Free-tier expansion providers (added 2026-05) ──
    # Priorities chosen so they fill gaps between primary providers and aggregators.

    # 7. Cerebras — ultra-fast Llama/Qwen, similar role to Groq
    if settings.cerebras_api_key.strip():
        from relaycoder.providers.cerebras import CerebrasProvider
        cerebras = CerebrasProvider(
            api_key=settings.cerebras_api_key,
            max_retries=settings.max_retries,
            retry_delay=settings.retry_delay,
        )
        pm.register_provider(cerebras, priority=7)
        registered.add("cerebras")

    # 8. SambaNova — Llama/DeepSeek/Qwen on RDU hardware
    if settings.sambanova_api_key.strip():
        from relaycoder.providers.sambanova import SambaNovaProvider
        sambanova = SambaNovaProvider(
            api_key=settings.sambanova_api_key,
            max_retries=settings.max_retries,
            retry_delay=settings.retry_delay,
        )
        pm.register_provider(sambanova, priority=8)
        registered.add("sambanova")

    # 9. GitHub Models — many vendors via GitHub PAT
    if settings.github_token.strip():
        from relaycoder.providers.github_models import GitHubModelsProvider
        github_models = GitHubModelsProvider(
            api_key=settings.github_token,
            max_retries=settings.max_retries,
            retry_delay=settings.retry_delay,
        )
        pm.register_provider(github_models, priority=9)
        registered.add("github_models")

    # 10. Hugging Face — community models via unified router
    if settings.hf_token.strip():
        from relaycoder.providers.huggingface import HuggingFaceProvider
        huggingface = HuggingFaceProvider(
            api_key=settings.hf_token,
            max_retries=settings.max_retries,
            retry_delay=settings.retry_delay,
        )
        pm.register_provider(huggingface, priority=10)
        registered.add("huggingface")

    # 20. Ollama (local) — only if base URL provided; no key needed
    if settings.ollama_base_url.strip():
        from relaycoder.providers.ollama import OllamaProvider
        ollama = OllamaProvider(
            base_url=settings.ollama_base_url,
            max_retries=settings.max_retries,
            retry_delay=settings.retry_delay,
        )
        pm.register_provider(ollama, priority=20)
        registered.add("ollama")

    # ── Last-resort aggregators (at the bottom) ──

    # 90. OpenRouter — fallback aggregator
    from relaycoder.providers.openrouter import OpenRouterProvider
    openrouter = OpenRouterProvider(
        api_keys=settings.openrouter_api_keys,
        base_url=settings.openrouter_base_url,
        app_name=settings.openrouter_app_name,
        max_retries=settings.max_retries,
        retry_delay=settings.retry_delay,
        fallback_models=[settings.fallback_model, settings.budget_model],
    )
    pm.register_provider(openrouter, priority=90)
    registered.add("openrouter")

    # 95. OpenCode (MiniMax) — absolute last resort
    if settings.opencode_api_key.strip():
        from relaycoder.providers.opencode import OpenCodeProvider
        opencode = OpenCodeProvider(
            api_key=settings.opencode_api_key,
            base_url=settings.opencode_base_url,
            max_retries=settings.max_retries,
            retry_delay=settings.retry_delay,
        )
        pm.register_provider(opencode, priority=95)
        registered.add("opencode")

    # Load providers.yaml overrides if present
    yaml_config = settings.load_providers_yaml()
    if yaml_config.get("fallback_chain"):
        pm.set_fallback_chain(yaml_config["fallback_chain"])

    logger.info("provider_manager_built", providers=sorted(registered))
    return pm, registered


class RelayManager:
    """
    Orchestrates the multi-agent coding relay.

    This is the primary controller. It:
    1. Initializes all agents and shared resources
    2. Routes tasks to models via ModelRouter
    3. Injects skill context into agent prompts
    4. Maintains engineering memory across sessions
    5. Monitors thresholds and triggers handoffs
    6. Tracks workspace diffs for efficient operations
    7. Persists state after every step
    8. Provides resume capability from any saved session
    """

    MAX_STEPS = 50          # Safety cap on execution steps
    MAX_REVIEW_RETRIES = 2  # Max times to retry after failed review

    def __init__(self, settings: Optional[Settings] = None):
        self.settings = settings or get_settings()
        self.settings.ensure_directories()

        # ── Provider System ──
        self.provider_manager, registered_providers = _build_provider_manager(self.settings)
        self.model_router = ModelRouter(
            default_model=self.settings.default_model,
            available_providers=registered_providers,
        )
        self.token_tracker = TokenTracker(self.settings.token_threshold_pct)

        # Apply model routing overrides from config
        routing_overrides = self.settings.get_model_routing()
        if routing_overrides:
            self.model_router.update_routing_table(routing_overrides)

        # Load routing from providers.yaml
        yaml_config = self.settings.load_providers_yaml()
        if yaml_config.get("routing"):
            self.model_router.update_routing_table(yaml_config["routing"])

        # ── Skills System ──
        self.skill_registry = SkillRegistry()
        self.skill_registry.discover()
        self.skill_loader = SkillLoader(self.skill_registry)

        # ── Engineering Memory ──
        self.engineering_memory = EngineeringMemory(self.settings.data_dir)

        # ── Workspace (Initial, may be re-setup per session) ──
        self.file_manager = FileManager(self.settings.workspace_dir)
        self.executor = CodeExecutor(
            timeout=self.settings.execution_timeout,
            workspace_dir=self.settings.workspace_dir,
        )
        self.checkpoint_manager = CheckpointManager(self.file_manager, self.settings.data_dir)
        self.workspace_tracker = WorkspaceTracker()
        # TaskQueue removed during cleanup (was orphan — instantiated but never used).

        # ── Memory Store ──
        self.store: MemoryStore = self._init_store()

        # ── Context Assembler (connects memory + skills to agents) ──
        self.context_assembler = ContextAssembler(
            engineering_memory=self.engineering_memory,
            skill_loader=self.skill_loader,
        )

        # ── Model Tracking ──
        self._current_model = self.settings.default_model
        self._registered_providers = registered_providers

        # ── Legacy compatibility ──
        self.client = self.provider_manager

    def _init_store(self) -> MemoryStore:
        if self.settings.use_redis:
            try:
                from relaycoder.memory.redis_store import RedisStore
                return RedisStore(self.settings.redis_url)
            except Exception as e:
                logger.warning("redis_fallback", error=str(e))
        return SQLiteStore(self.settings.db_path)

    def _make_agents(self, model: str) -> dict[AgentRole, object]:
        """Create agents with context assembler for memory + skills injection."""
        ctx = self.context_assembler
        decision_planner = self.model_router.route(AgentRole.PLANNER)
        decision_coder = self.model_router.route(AgentRole.CODER)
        decision_debugger = self.model_router.route(AgentRole.DEBUGGER)
        decision_reviewer = self.model_router.route(AgentRole.REVIEWER)

        return {
            AgentRole.PLANNER: PlannerAgent(
                client=self.provider_manager,
                token_tracker=self.token_tracker,
                model=decision_planner.model or model,
                fallback_models=decision_planner.fallback_models,
                model_router=self.model_router,
                agent_id=f"planner_{uuid4().hex[:4]}",
                context_assembler=ctx,
            ),
            AgentRole.CODER: CoderAgent(
                client=self.provider_manager,
                token_tracker=self.token_tracker,
                model=decision_coder.model or model,
                fallback_models=decision_coder.fallback_models,
                model_router=self.model_router,
                agent_id=f"coder_{uuid4().hex[:4]}",
                file_manager=self.file_manager,
                executor=self.executor,
                context_assembler=ctx,
            ),
            AgentRole.DEBUGGER: DebuggerAgent(
                client=self.provider_manager,
                token_tracker=self.token_tracker,
                model=decision_debugger.model or model,
                fallback_models=decision_debugger.fallback_models,
                model_router=self.model_router,
                agent_id=f"debugger_{uuid4().hex[:4]}",
                file_manager=self.file_manager,
                executor=self.executor,
                context_assembler=ctx,
            ),
            AgentRole.REVIEWER: ReviewerAgent(
                client=self.provider_manager,
                token_tracker=self.token_tracker,
                model=decision_reviewer.model or model,
                fallback_models=decision_reviewer.fallback_models,
                model_router=self.model_router,
                agent_id=f"reviewer_{uuid4().hex[:4]}",
                file_manager=self.file_manager,
                workspace_tracker=self.workspace_tracker,
                context_assembler=ctx,
            ),
        }

    def _next_model(self) -> str:
        """Get the next fallback model from settings."""
        fallbacks = [
            self.settings.default_model,
            self.settings.fallback_model,
            self.settings.budget_model,
        ]
        # Find current model in list and rotate
        try:
            idx = fallbacks.index(self._current_model)
            next_idx = (idx + 1) % len(fallbacks)
        except ValueError:
            next_idx = 0
        model = fallbacks[next_idx]
        self._current_model = model
        logger.info("model_rotated", new_model=model)
        return model

    def get_workspace_dir(self, session_id: str) -> Path:
        """Get the workspace directory for a specific session."""
        if self.settings.workspace_mode == "isolated":
            return self.settings.workspace_dir / f"session_{session_id}"
        return self.settings.workspace_dir

    def _setup_workspace(self, session_id: str):
        """Re-initialize workspace components for a specific session."""
        target_dir = self.get_workspace_dir(session_id)
        self.file_manager = FileManager(target_dir)
        self.executor = CodeExecutor(
            timeout=self.settings.execution_timeout,
            workspace_dir=target_dir,
        )
        self.checkpoint_manager = CheckpointManager(self.file_manager, self.settings.data_dir)

    # ── Public API ────────────────────────────────────────────

    async def run_task(
        self,
        task_goal: str,
        task_description: str = "",
        session_id: Optional[str] = None,
    ) -> TaskState:
        """
        Run a new coding task from scratch.

        Args:
            task_goal: Short description of what to build/fix
            task_description: Optional detailed requirements
            session_id: Optional session ID (generated if not provided)

        Returns:
            Final TaskState when task completes or fails
        """
        await self.store.initialize()

        # Initialize engineering memory
        sid = session_id or uuid4().hex[:12]
        
        # Isolate workspace
        self._setup_workspace(sid)

        # Initialize engineering memory
        eng_state = self.engineering_memory.load(sid)
        eng_state.project_goal = task_goal
        self.engineering_memory.save(eng_state, sid)

        # Set workspace baseline for diff tracking
        baseline = self.workspace_tracker.snapshot_hashes(self.file_manager.workspace_dir)
        self.workspace_tracker.set_baseline(baseline)

        # Create initial state
        state = TaskState(
            task_goal=task_goal,
            task_description=task_description,
            session_id=sid,
            status=TaskStatus.PLANNING,
            current_model=self._current_model,
        )

        await self.store.save_session(
            state.session_id,
            {"task_goal": task_goal, "status": "active"}
        )
        await self.store.save_state(state)

        logger.info(
            "task_started",
            task_id=state.task_id,
            session_id=state.session_id,
            goal=task_goal[:100],
            providers=len(self.provider_manager.get_available_providers()),
            skills=len(self.skill_registry.get_all_skills()),
        )

        return await self._run_loop(state)

    async def resume_task(self, session_id: str) -> TaskState:
        """
        Resume an interrupted task from saved state.

        Args:
            session_id: The session ID to resume

        Returns:
            Final TaskState
        """
        await self.store.initialize()

        state = await self.store.load_latest_state(session_id)
        if not state:
            raise ValueError(f"Session {session_id} not found")

        # Reload engineering memory
        self.engineering_memory.load(session_id)

        # Isolate workspace
        self._setup_workspace(session_id)

        # Re-establish baseline
        baseline = self.workspace_tracker.snapshot_hashes(self.file_manager.workspace_dir)
        self.workspace_tracker.set_baseline(baseline)

        logger.info(
            "task_resumed",
            task_id=state.task_id,
            session_id=session_id,
            completed_steps=len(state.completed_steps),
            pending=len(state.pending_tasks),
        )

        # Restore workspace files
        state.current_model = self._current_model
        state.status = TaskStatus.IN_PROGRESS

        return await self._run_loop(state)

    # ── Execution Loop ────────────────────────────────────────

    async def _run_loop(self, state: TaskState) -> TaskState:
        """Main execution loop — plan, code, debug, review, repeat."""
        agents = self._make_agents(self._current_model)
        step_count = 0
        review_retries = 0

        try:
            # Phase 1: Planning
            if not state.plan_steps and state.status == TaskStatus.PLANNING:
                state = await self._run_planning(state, agents)
                if state.status == TaskStatus.FAILED:
                    return state

            # Phase 2: Execution loop
            state.status = TaskStatus.IN_PROGRESS

            while step_count < self.MAX_STEPS:
                step_count += 1

                # Check for handoff need before each step
                if self._needs_handoff(agents):
                    state, agents = await self._perform_handoff(state, agents)
                    if state.status == TaskStatus.FAILED:
                        return state

                # Determine what to do next
                next_action = self._decide_next_action(state, review_retries)

                logger.info(
                    "loop_step",
                    step=step_count,
                    action=next_action,
                    pending=len(state.pending_tasks),
                )

                if next_action == "complete":
                    state.status = TaskStatus.COMPLETED
                    break
                elif next_action == "code":
                    state = await self._run_coding_step(state, agents)
                elif next_action == "debug":
                    state = await self._run_debug_step(state, agents)
                elif next_action == "review":
                    state.status = TaskStatus.REVIEWING
                    state, passed = await self._run_review_step(state, agents)
                    if passed:
                        state.status = TaskStatus.COMPLETED
                        break
                    else:
                        review_retries += 1
                        if review_retries > self.MAX_REVIEW_RETRIES:
                            logger.warning("max_review_retries", retries=review_retries)
                            state.status = TaskStatus.COMPLETED  # Accept as-is
                            break
                        state.status = TaskStatus.IN_PROGRESS
                elif next_action == "failed":
                    state.status = TaskStatus.FAILED
                    break

                # Save state and checkpoint after every step
                self._sync_files_to_state(state)
                await self.store.save_state(state)

                # Save engineering memory
                self.engineering_memory.save(session_id=state.session_id)

                # Create checkpoint every 3 steps
                if step_count % 3 == 0:
                    self.checkpoint_manager.create_checkpoint(
                        state, label=f"Step {step_count}"
                    )

        except Exception as e:
            logger.error("loop_error", error=str(e), step=step_count)
            state.add_error("orchestration_error", str(e))
            state.status = TaskStatus.FAILED

        finally:
            # Final save
            self._sync_files_to_state(state)
            await self.store.save_state(state)
            self.engineering_memory.save(session_id=state.session_id)
            await self.provider_manager.close_all()
            if hasattr(self.store, "close"):
                await self.store.close()

            # Log workspace diff stats
            ws_stats = self.workspace_tracker.write_stats
            logger.info(
                "task_finished",
                task_id=state.task_id,
                status=state.status.value,
                steps_completed=len(state.completed_steps),
                total_tokens=self.token_tracker.get_summary()["total_tokens"],
                writes_total=ws_stats.get("total_writes", 0),
                writes_skipped=ws_stats.get("skipped_writes", 0),
                active_skills=self.skill_loader.active_skill_names,
            )

        return state

    # ── Phase Handlers ────────────────────────────────────────

    async def _run_planning(
        self, state: TaskState, agents: dict
    ) -> TaskState:
        """Run the planner to create the execution plan with Grill Me."""
        planner: PlannerAgent = agents[AgentRole.PLANNER]

        logger.info("planning_start", task_id=state.task_id)
        step = StepResult(
            description="Plan task execution",
            status=StepStatus.IN_PROGRESS,
            agent_role=AgentRole.PLANNER,
            started_at=datetime.now(timezone.utc),
        )
        state.current_step = step

        result = await planner.execute(state)

        if not result.success or not result.plan_steps:
            state.add_error("planning_failed", result.output or "No plan generated")
            state.status = TaskStatus.FAILED
            return state

        # ── Grill Me: Interactive Clarification ──
        if result.questions_for_user and not state.user_answers:
            state.clarification_questions = result.questions_for_user
            logger.info("grill_me_questions", count=len(result.questions_for_user))

            print("\n╭─── 🔥 GRILL ME ───────────────────────────────────╮")
            print("│  The planner has questions to improve the plan.   │")
            print("│  Answer them or press Enter to skip.              │")
            print("╰───────────────────────────────────────────────────╯\n")

            answers_provided = False
            for i, question in enumerate(result.questions_for_user, 1):
                print(f"  [{i}] {question}")
                try:
                    answer = (await asyncio.to_thread(input, "  ➜  Your answer (Enter to skip): ")).strip()
                    if answer:
                        state.user_answers[question] = answer
                        answers_provided = True
                except (EOFError, KeyboardInterrupt):
                    break

            # If user provided answers, re-plan with the new context
            if answers_provided:
                logger.info("grill_me_replan", answers=len(state.user_answers))
                print("\n  ⟳ Re-planning with your answers...\n")
                result = await planner.execute(state)
                if not result.success or not result.plan_steps:
                    state.add_error("replan_failed", result.output or "Re-planning failed")
                    state.status = TaskStatus.FAILED
                    return state
            else:
                print("\n  → Proceeding with autonomous assumptions.\n")

        state.plan_steps = result.plan_steps
        state.pending_tasks = list(result.plan_steps)
        state.next_recommended_action = result.next_action or "start_coding"

        step.output = result.output
        step.token_usage = result.token_usage
        state.add_completed_step(step)

        # Update engineering memory
        self.engineering_memory.set_architecture_summary(
            f"Plan: {len(result.plan_steps)} steps for: {state.task_goal[:100]}"
        )
        self.engineering_memory.update_from_step(step, state.session_id)

        await self.store.log_agent_action(
            state.task_id, "planner", "plan_created",
            {"steps": len(result.plan_steps), "tokens": result.token_usage.total_tokens}
        )

        logger.info("planning_done", steps=len(result.plan_steps))
        return state

    async def _run_coding_step(
        self, state: TaskState, agents: dict
    ) -> TaskState:
        """Execute the next pending coding step with skill injection."""
        coder: CoderAgent = agents[AgentRole.CODER]

        # Pop next pending task
        if not state.pending_tasks:
            return state

        task_desc = state.pending_tasks[0]
        step = StepResult(
            description=task_desc,
            status=StepStatus.IN_PROGRESS,
            step_number=len(state.completed_steps) + 1,
            agent_role=AgentRole.CODER,
            started_at=datetime.now(timezone.utc),
        )
        state.current_step = step
        state.pending_tasks = state.pending_tasks[1:]  # Remove from pending

        # Update engineering memory focus
        self.engineering_memory.set_current_focus(task_desc)

        logger.info("coding_step", description=task_desc[:80])

        # Take snapshot before coding for diff generation
        self.workspace_tracker.take_pre_change_snapshots(self.file_manager.workspace_dir)

        result = await coder.execute(state)

        step.output = result.output[:2000]  # Truncate for storage
        step.files_created = result.files_created
        step.files_modified = result.files_modified
        step.errors = result.errors
        step.token_usage = result.token_usage

        if result.errors:
            for err in result.errors:
                state.add_error("coding_error", err)

        state.add_completed_step(step)
        state.next_recommended_action = result.next_action

        # Update engineering memory
        self.engineering_memory.update_from_step(step, state.session_id)

        await self.store.log_agent_action(
            state.task_id, "coder", "step_executed",
            {
                "step": task_desc[:100],
                "files_created": result.files_created,
                "files_modified": result.files_modified,
                "errors": len(result.errors),
            }
        )

        # Check if handoff is needed after this step
        if result.handoff_needed:
            state, agents = await self._perform_handoff(state, agents)

        return state

    async def _run_debug_step(
        self, state: TaskState, agents: dict
    ) -> TaskState:
        """Run the debugger on unresolved errors."""
        debugger: DebuggerAgent = agents[AgentRole.DEBUGGER]

        step = StepResult(
            description="Debug unresolved errors",
            status=StepStatus.IN_PROGRESS,
            step_number=len(state.completed_steps) + 1,
            agent_role=AgentRole.DEBUGGER,
            started_at=datetime.now(timezone.utc),
        )
        state.current_step = step

        # Take snapshot before debugging for diff generation
        self.workspace_tracker.take_pre_change_snapshots(self.file_manager.workspace_dir)

        result = await debugger.execute(state)

        step.output = result.output[:2000]
        step.files_modified = result.files_modified
        step.token_usage = result.token_usage

        if result.success:
            # Mark errors as resolved
            for err in state.known_errors:
                if not err.resolved:
                    err.resolved = True

        state.add_completed_step(step)
        state.next_recommended_action = result.next_action

        # Update engineering memory
        self.engineering_memory.update_from_step(step, state.session_id)

        return state

    async def _run_review_step(
        self, state: TaskState, agents: dict
    ) -> tuple[TaskState, bool]:
        """Run the reviewer and return (state, passed)."""
        reviewer: ReviewerAgent = agents[AgentRole.REVIEWER]

        step = StepResult(
            description="Review generated code",
            status=StepStatus.IN_PROGRESS,
            step_number=len(state.completed_steps) + 1,
            agent_role=AgentRole.REVIEWER,
            started_at=datetime.now(timezone.utc),
        )
        state.current_step = step

        result = await reviewer.execute(state)

        step.output = result.output[:2000]
        step.token_usage = result.token_usage
        passed = result.next_action == "task_complete"

        if not passed and result.errors:
            for err in result.errors:
                state.add_error("review_issue", err)
            # Add review feedback as pending tasks for re-coding
            if result.errors:
                state.pending_tasks = [
                    f"Fix review issue: {e}" for e in result.errors[:3]
                ] + state.pending_tasks

        state.add_completed_step(step)

        # Update engineering memory
        self.engineering_memory.update_from_step(step, state.session_id)

        return state, passed

    # ── Handoff Logic ─────────────────────────────────────────

    def _needs_handoff(self, agents: dict) -> bool:
        """Check if any active agent needs a handoff."""
        for agent in agents.values():
            if hasattr(agent, "needs_handoff") and agent.needs_handoff():
                return True
        return False

    async def _perform_handoff(
        self, state: TaskState, agents: dict
    ) -> tuple[TaskState, dict]:
        """
        Execute a handoff: save state, switch model, create new agents.

        Enhanced handoff that transfers:
        - Compressed engineering state (not full history)
        - Workspace diffs (not full files)
        - Pending tasks + active skills
        - Provider health status
        """
        from_role = state.current_agent or AgentRole.CODER
        next_model = self._next_model()

        logger.info(
            "handoff_starting",
            from_model=self._current_model,
            to_model=next_model,
            reason="token_threshold",
            step=len(state.completed_steps),
        )

        # Generate handoff summary with engineering context
        summary = state.get_compressed_summary()
        eng_context = self.engineering_memory.state.get_context_summary(max_length=500)
        if eng_context:
            summary += f"\n\nENGINEERING CONTEXT:\n{eng_context}"

        # Include workspace diff in handoff
        ws_diff = self.workspace_tracker.detect_changes()
        if ws_diff.has_changes:
            summary += f"\n\nWORKSPACE CHANGES: {ws_diff.get_summary()}"

        # Include active skills
        active_skills = self.skill_loader.active_skill_names
        if active_skills:
            summary += f"\n\nACTIVE SKILLS: {', '.join(active_skills)}"

        # Record the handoff
        handoff = AgentHandoff(
            from_agent=from_role,
            to_agent=AgentRole.CODER,
            reason=HandoffReason.TOKEN_LIMIT,
            summary=summary,
            context_for_next=f"Continue from step {len(state.completed_steps)+1}. {state.next_recommended_action}",
            token_usage=self.token_tracker.get_snapshot(self._current_model),
        )
        state.record_handoff(handoff)

        # Persist handoff
        await self.store.log_handoff(state.task_id, {
            "from_agent": from_role.value,
            "to_agent": AgentRole.CODER.value,
            "reason": HandoffReason.TOKEN_LIMIT.value,
            "summary": summary,
            "token_usage": handoff.token_usage.model_dump(),
        })

        # Checkpoint workspace
        self._sync_files_to_state(state)
        self.checkpoint_manager.create_checkpoint(state, label="pre_handoff")
        await self.store.save_state(state)

        # Switch model and create fresh agents
        self._current_model = next_model
        new_agents = self._make_agents(next_model)
        state.current_model = next_model

        # Reset workspace tracker baseline
        baseline = self.workspace_tracker.snapshot_hashes(self.settings.workspace_dir)
        self.workspace_tracker.set_baseline(baseline)

        logger.info(
            "handoff_complete",
            new_model=next_model,
            pending_steps=len(state.pending_tasks),
        )

        return state, new_agents

    # ── Decision Logic ────────────────────────────────────────

    def _decide_next_action(self, state: TaskState, review_retries: int) -> str:
        """
        Decide what to do next based on current state.

        Returns: "code" | "debug" | "review" | "complete" | "failed"
        """
        unresolved_errors = [e for e in state.known_errors if not e.resolved]

        # If there are unresolved errors, debug first
        if unresolved_errors and len(unresolved_errors) > 0:
            # But only if we have files to debug
            if state.current_files:
                return "debug"

        # If there are pending tasks, keep coding
        if state.pending_tasks:
            return "code"

        # No pending tasks and no errors — time to review
        if state.current_files and state.completed_steps:
            return "review"

        # Nothing done at all — something went wrong
        if not state.completed_steps and not state.current_files:
            return "failed"

        return "complete"

    # ── Helpers ───────────────────────────────────────────────

    def _sync_files_to_state(self, state: TaskState):
        """Update state's file map from the actual workspace."""
        try:
            state.current_files = self.file_manager.get_file_hashes()
        except Exception as e:
            logger.warning("file_sync_failed", error=str(e))

    async def get_session_status(self, session_id: str) -> Optional[dict]:
        """Get status of a session."""
        await self.store.initialize()
        state = await self.store.load_latest_state(session_id)
        if not state:
            return None
        return {
            "session_id": session_id,
            "task_id": state.task_id,
            "task_goal": state.task_goal,
            "status": state.status.value,
            "completed_steps": len(state.completed_steps),
            "pending_steps": len(state.pending_tasks),
            "files": list(state.current_files.keys()),
            "handoffs": len(state.agent_history),
            "token_usage": self.token_tracker.get_summary(),
        }

    async def list_sessions(self) -> list[dict]:
        """List all sessions."""
        await self.store.initialize()
        return await self.store.list_sessions()

    async def rollback_session(self, session_id: str) -> bool:
        """Rollback workspace to the last checkpoint for a session."""
        checkpoint_id = self.checkpoint_manager.get_latest_checkpoint_id(session_id)
        if not checkpoint_id:
            return False
        restored_state = self.checkpoint_manager.restore_checkpoint(checkpoint_id)
        if restored_state:
            await self.store.initialize()
            await self.store.save_state(restored_state)
            return True
        return False
