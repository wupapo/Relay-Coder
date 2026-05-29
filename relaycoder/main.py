"""
RelayCoder CLI — command-line interface.

Commands:
  run       Start a new coding task
  resume    Resume an interrupted session
  status    Show session status
  list      List all sessions
  rollback  Rollback workspace to last checkpoint
  config    Show current configuration
  providers Show provider status and health
  skills    List available skills
  memory    Show engineering memory state
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import Optional

import click
from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from relaycoder.config import get_settings
from relaycoder.core.relay_manager import RelayManager
from relaycoder.core.state import TaskStatus
from relaycoder.utils.logger import setup_logging
from relaycoder.utils.sanitizer import sanitize_task_input

console = Console()

BANNER = """
╦═╗  ╔═╗  ╦  ╔═╗  ╦ ╦  ╔═╗  ╔═╗  ╔╦╗  ╔═╗  ╦═╗
╠╦╝  ║╣   ║  ╠═╣  ╚╦╝  ║    ║ ║   ║║  ║╣   ╠╦╝
╩╚═  ╚═╝  ╩  ╩ ╩   ╩   ╚═╝  ╚═╝  ═╩╝  ╚═╝  ╩╚═

Multi-Agent Coding Relay System v2
"""


def _print_banner():
    console.print(Panel(
        BANNER.strip(),
        style="bold cyan",
        border_style="cyan",
        padding=(0, 2),
    ))


def _status_color(status: str) -> str:
    colors = {
        "completed": "green",
        "in_progress": "yellow",
        "planning": "blue",
        "failed": "red",
        "handed_off": "magenta",
        "paused": "dim",
    }
    return colors.get(status, "white")


@click.group()
@click.version_option("0.2.0", prog_name="relaycoder")
def cli():
    """RelayCoder — autonomous multi-agent coding relay system."""
    pass


# ── run ───────────────────────────────────────────────────────

@cli.command()
@click.argument("task", required=False)
@click.option("--file", "-f", "task_file", type=click.Path(exists=True),
              help="Read task from a file instead of argument")
@click.option("--session", "-s", help="Custom session ID")
@click.option("--model", "-m", help="Override default model")
@click.option("--dry-run", is_flag=True, help="Run without real API calls (requires no API keys)")
@click.option("--verbose", "-v", is_flag=True, help="Enable debug logging")
def run(task, task_file, session, model, dry_run, verbose):
    """Start a new coding task.

    \b
    Examples:
      relaycoder run "Build a REST API for user management"
      relaycoder run --file task.txt
      relaycoder run "Debug my script" --dry-run
    """
    _print_banner()

    # Load task text
    if task_file:
        task = Path(task_file).read_text(encoding="utf-8")
    elif not task:
        task = click.prompt("Enter your coding task")

    # Sanitize input
    try:
        task = sanitize_task_input(task)
    except ValueError as e:
        console.print(f"[red]Error:[/red] {e}")
        sys.exit(1)

    settings = get_settings()
    from uuid import uuid4
    session = session or uuid4().hex[:12]

    # Setup logging
    setup_logging(
        level="DEBUG" if verbose else settings.log_level,
        log_dir=settings.log_dir,
        session_id=session,
    )

    # Override model if requested
    if model:
        settings.default_model = model

    # Show config summary
    relay = RelayManager(settings)
    providers = relay.provider_manager.get_all_providers()
    provider_names = [p.display_name for p in providers if p.is_enabled]

    console.print(Panel(
        f"[bold]Task:[/bold] {task[:200]}\n"
        f"[bold]Model:[/bold] {settings.default_model}\n"
        f"[bold]Providers:[/bold] {', '.join(provider_names) or '[red]NONE[/red]'}\n"
        f"[bold]Skills:[/bold] {len(relay.skill_registry.get_all_skills())} loaded\n"
        f"[bold]Workspace:[/bold] {relay.get_workspace_dir(session)}\n"
        f"[bold]Mode:[/bold] {'[yellow]DRY RUN[/yellow]' if dry_run or not settings.has_api_keys else '[green]LIVE[/green]'}",
        title="Starting Task",
        border_style="cyan",
    ))

    if not settings.has_api_keys and not dry_run:
        console.print(
            "[yellow]⚠️  No API keys found in .env — running in dry-run mode.[/yellow]"
        )

    # Run the relay
    try:
        state = asyncio.run(relay.run_task(task, session_id=session))
    except KeyboardInterrupt:
        console.print("\n[yellow]Interrupted. Session state was saved.[/yellow]")
        sys.exit(130)
    except Exception as e:
        console.print(f"\n[red]Fatal error:[/red] {e}")
        if verbose:
            import traceback
            traceback.print_exc()
        sys.exit(1)

    # Print summary
    _print_task_summary(state, relay.token_tracker.get_summary())


# ── resume ────────────────────────────────────────────────────

@cli.command()
@click.argument("session_id")
@click.option("--verbose", "-v", is_flag=True)
def resume(session_id, verbose):
    """Resume an interrupted coding session.

    \b
    Examples:
      relaycoder resume abc123def456
    """
    _print_banner()

    settings = get_settings()
    setup_logging(
        level="DEBUG" if verbose else settings.log_level,
        log_dir=settings.log_dir,
        session_id=session_id,
    )

    console.print(f"[cyan]Resuming session:[/cyan] {session_id}")

    relay = RelayManager(settings)
    try:
        state = asyncio.run(relay.resume_task(session_id))
    except ValueError as e:
        console.print(f"[red]Error:[/red] {e}")
        sys.exit(1)
    except KeyboardInterrupt:
        console.print("\n[yellow]Interrupted. Progress was saved.[/yellow]")
        sys.exit(130)

    _print_task_summary(state, relay.token_tracker.get_summary())


# ── status ────────────────────────────────────────────────────

@cli.command()
@click.argument("session_id")
def status(session_id):
    """Show the status of a coding session.

    \b
    Examples:
      relaycoder status abc123def456
    """
    settings = get_settings()
    relay = RelayManager(settings)

    result = asyncio.run(relay.get_session_status(session_id))

    if not result:
        console.print(f"[red]Session not found:[/red] {session_id}")
        sys.exit(1)

    color = _status_color(result["status"])

    console.print(Panel(
        f"[bold]Session:[/bold] {session_id}\n"
        f"[bold]Goal:[/bold] {result['task_goal'][:200]}\n"
        f"[bold]Status:[/bold] [{color}]{result['status'].upper()}[/{color}]\n"
        f"[bold]Completed Steps:[/bold] {result['completed_steps']}\n"
        f"[bold]Pending Steps:[/bold] {result['pending_steps']}\n"
        f"[bold]Handoffs:[/bold] {result['handoffs']}\n"
        f"[bold]Files:[/bold] {len(result['files'])}",
        title="Session Status",
        border_style="cyan",
    ))

    if result["files"]:
        console.print("\n[bold]Workspace Files:[/bold]")
        for f in result["files"]:
            if ".snapshots" not in f:
                console.print(f"  📄 {f}")


# ── list ──────────────────────────────────────────────────────

@cli.command("list")
def list_sessions():
    """List all coding sessions."""
    settings = get_settings()
    relay = RelayManager(settings)

    sessions = asyncio.run(relay.list_sessions())

    if not sessions:
        console.print("[dim]No sessions found.[/dim]")
        return

    table = Table(
        title="RelayCoder Sessions",
        box=box.ROUNDED,
        border_style="cyan",
        show_lines=True,
    )
    table.add_column("Session ID", style="cyan", no_wrap=True)
    table.add_column("Goal", max_width=50)
    table.add_column("Status", justify="center")
    table.add_column("Updated", style="dim")

    for s in sessions:
        color = _status_color(s.get("status", ""))
        status_text = f"[{color}]{s.get('status', '?').upper()}[/{color}]"
        table.add_row(
            s["session_id"],
            s.get("task_goal", "")[:50],
            status_text,
            s.get("updated_at", "")[:19].replace("T", " "),
        )

    console.print(table)


# ── rollback ──────────────────────────────────────────────────

@cli.command()
@click.argument("session_id")
@click.option("--confirm", is_flag=True, help="Skip confirmation prompt")
def rollback(session_id, confirm):
    """Rollback workspace to the last checkpoint.

    \b
    Examples:
      relaycoder rollback abc123def456
    """
    if not confirm:
        click.confirm(
            f"⚠️  Rollback session {session_id} to last checkpoint? This cannot be undone.",
            abort=True
        )

    settings = get_settings()
    relay = RelayManager(settings)

    success = asyncio.run(relay.rollback_session(session_id))

    if success:
        console.print(f"[green]✅ Workspace rolled back successfully for session {session_id}[/green]")
    else:
        console.print(f"[red]❌ No checkpoint found for session {session_id}[/red]")
        sys.exit(1)


# ── config ────────────────────────────────────────────────────

@cli.command()
def config():
    """Show current RelayCoder configuration."""
    settings = get_settings()

    masked_keys = [
        k[:12] + "****" if len(k) > 12 else "****"
        for k in settings.openrouter_api_keys
    ]

    # Provider status
    provider_lines = []
    if settings.openrouter_api_keys:
        provider_lines.append(f"  OpenRouter: {len(settings.openrouter_api_keys)} key(s)")
    if settings.anthropic_api_key.strip():
        provider_lines.append(f"  Anthropic:  ✅ configured")
    if settings.openai_api_key.strip():
        provider_lines.append(f"  OpenAI:     ✅ configured")
    if settings.opencode_api_key.strip():
        provider_lines.append(f"  OpenCode:   ✅ configured")
    if not provider_lines:
        provider_lines.append("  [red]No providers configured[/red]")

    # Model routing
    routing = settings.get_model_routing()
    routing_lines = []
    for role in ["planner", "coder", "debugger", "reviewer"]:
        model = routing.get(role, "(default)")
        routing_lines.append(f"  {role:>10}: {model}")

    console.print(Panel(
        f"[bold]Providers:[/bold]\n"
        + "\n".join(provider_lines) + "\n\n"
        f"[bold]Models:[/bold]\n"
        f"  Default:  {settings.default_model}\n"
        f"  Fallback: {settings.fallback_model}\n"
        f"  Budget:   {settings.budget_model}\n\n"
        f"[bold]Model Routing:[/bold]\n"
        + "\n".join(routing_lines) + "\n\n"
        f"[bold]Token Management:[/bold]\n"
        f"  Handoff threshold: {settings.token_threshold_pct}%\n"
        f"  Max retries: {settings.max_retries}\n\n"
        f"[bold]Paths:[/bold]\n"
        f"  Workspace: {settings.workspace_dir}\n"
        f"  Database:  {settings.db_path}\n"
        f"  Data:      {settings.data_dir}\n"
        f"  Logs:      {settings.log_dir}\n\n"
        f"[bold]Execution:[/bold]\n"
        f"  Timeout: {settings.execution_timeout}s\n"
        f"  Code execution: {'enabled' if settings.allow_code_execution else 'disabled'}\n"
        f"  Storage: {'Redis' if settings.use_redis else 'SQLite'}",
        title="⚙️  RelayCoder Configuration",
        border_style="cyan",
    ))


# ── providers ─────────────────────────────────────────────────

@cli.command()
def providers():
    """Show provider status and health."""
    settings = get_settings()
    relay = RelayManager(settings)

    statuses = relay.provider_manager.get_all_status()

    if not statuses:
        console.print("[dim]No providers registered.[/dim]")
        return

    table = Table(
        title="LLM Providers",
        box=box.ROUNDED,
        border_style="cyan",
        show_lines=True,
    )
    table.add_column("Provider", style="bold")
    table.add_column("Status", justify="center")
    table.add_column("Enabled", justify="center")
    table.add_column("Requests", justify="right")
    table.add_column("Errors", justify="right")
    table.add_column("Tokens", justify="right")

    for s in statuses:
        health = s.get("health", {})
        status = health.get("status", "unknown")

        status_colors = {
            "healthy": "green", "degraded": "yellow",
            "rate_limited": "red", "cooldown": "red",
            "disabled": "dim", "unknown": "dim",
        }
        color = status_colors.get(status, "white")

        table.add_row(
            s.get("display_name", s.get("name", "?")),
            f"[{color}]{status.upper()}[/{color}]",
            "✅" if s.get("enabled") else "❌",
            str(health.get("total_requests", 0)),
            str(health.get("total_errors", 0)),
            f"{health.get('total_tokens', 0):,}",
        )

    console.print(table)

    # Show routing table
    routing = relay.model_router.get_routing_table()
    console.print("\n[bold]Model Routing:[/bold]")
    for role, model in routing.items():
        console.print(f"  {role:>12} → {model}")


# ── skills ────────────────────────────────────────────────────

@cli.command()
def skills():
    """List available skills."""
    from relaycoder.skills.registry import SkillRegistry

    registry = SkillRegistry()
    registry.discover()
    skill_list = registry.get_skill_summary()

    if not skill_list:
        console.print("[dim]No skills found.[/dim]")
        return

    table = Table(
        title="Available Skills",
        box=box.ROUNDED,
        border_style="cyan",
        show_lines=True,
    )
    table.add_column("Name", style="bold")
    table.add_column("Category", style="cyan")
    table.add_column("Description", max_width=60)
    table.add_column("Triggers", justify="right")

    for s in skill_list:
        table.add_row(
            s["name"],
            s["category"],
            s["description"],
            str(s["triggers"]),
        )

    console.print(table)


# ── memory ────────────────────────────────────────────────────

@cli.command()
@click.argument("session_id", required=False)
def memory(session_id):
    """Show engineering memory state.

    \b
    Examples:
      relaycoder memory
      relaycoder memory abc123def456
    """
    from relaycoder.engineering.memory_manager import EngineeringMemory

    settings = get_settings()
    eng = EngineeringMemory(settings.data_dir)

    sid = session_id or "default"
    state = eng.load(sid)
    summary = eng.get_state_summary()

    console.print(Panel(
        f"[bold]Project Goal:[/bold] {summary['project_goal']}\n"
        f"[bold]Current Focus:[/bold] {summary['current_focus']}\n"
        f"[bold]Known Bugs:[/bold] {summary['known_bugs']}\n"
        f"[bold]Resolved Bugs:[/bold] {summary['resolved_bugs']}\n"
        f"[bold]Created Files:[/bold] {summary['created_files']}\n"
        f"[bold]Modified Files:[/bold] {summary['modified_files']}\n"
        f"[bold]Patterns:[/bold] {', '.join(summary['patterns']) or '(none)'}\n"
        f"[bold]Decisions:[/bold] {summary['decisions']}\n"
        f"[bold]Recent Failures:[/bold] {summary['failures']}\n"
        f"[bold]Version:[/bold] {summary['version']}\n"
        f"[bold]Updated:[/bold] {summary['updated_at'][:19].replace('T', ' ') if summary['updated_at'] else 'never'}",
        title=f"🧠 Engineering Memory ({sid})",
        border_style="cyan",
    ))


# ── Helpers ───────────────────────────────────────────────────

def _print_task_summary(state, token_summary: dict):
    """Print a summary panel after task completion."""
    color = _status_color(state.status.value)
    status_icon = "✅" if state.status == TaskStatus.COMPLETED else "❌"

    files = [f for f in state.current_files.keys() if ".snapshots" not in f]

    console.print(Panel(
        f"{status_icon} [{color} bold]{state.status.value.upper()}[/{color} bold]\n\n"
        f"[bold]Session:[/bold] {state.session_id}\n"
        f"[bold]Goal:[/bold] {state.task_goal[:150]}\n"
        f"[bold]Steps Completed:[/bold] {len(state.completed_steps)}\n"
        f"[bold]Handoffs:[/bold] {len(state.agent_history)}\n"
        f"[bold]Files Created:[/bold] {len(files)}\n"
        f"[bold]Total Tokens:[/bold] {token_summary.get('total_tokens', 0):,}\n"
        f"[bold]Est. Cost:[/bold] ${token_summary.get('total_cost', 0):.4f}\n"
        f"[bold]Workspace:[/bold] {get_settings().workspace_dir} (Mode: {get_settings().workspace_mode})",
        title="Task Summary",
        border_style=color,
    ))

    if files:
        console.print("\n[bold]Generated Files:[/bold]")
        for f in files[:20]:
            console.print(f"  📄 {f}")
        if len(files) > 20:
            console.print(f"  ... and {len(files) - 20} more")

    console.print(
        f"\n[dim]Resume with: [bold]relaycoder resume {state.session_id}[/bold][/dim]"
    )


# ── serve (proxy) ─────────────────────────────────────────────

@cli.command()
@click.option("--host", default="127.0.0.1", help="Bind address (default: 127.0.0.1)")
@click.option("--port", default=8000, type=int, help="Bind port (default: 8000)")
@click.option("--log-level", default="info", help="uvicorn log level")
def serve(host, port, log_level):
    """Run RelayCoder as an OpenAI-compatible HTTP proxy.

    Exposes the multi-provider chain at /v1/chat/completions so external
    agent tools (opencode.ai, aider, continue, etc.) can use it as a
    drop-in OpenAI endpoint.

    \b
    Examples:
      relaycoder serve
      relaycoder serve --port 8080
      relaycoder serve --host 0.0.0.0 --port 8000
    """
    from relaycoder.proxy.server import run

    _print_banner()
    settings = get_settings()
    relay = RelayManager(settings)
    providers = relay.provider_manager.get_all_providers()
    provider_names = [p.display_name for p in providers if p.is_enabled]

    console.print(Panel(
        f"[bold]Endpoint:[/bold] http://{host}:{port}/v1/chat/completions\n"
        f"[bold]Models:[/bold]   http://{host}:{port}/v1/models\n"
        f"[bold]Health:[/bold]   http://{host}:{port}/health\n"
        f"[bold]Providers:[/bold] {', '.join(provider_names) or '[red]NONE[/red]'}\n\n"
        f"[dim]Configure opencode.ai / aider to use this as their OpenAI base_url.[/dim]\n"
        f"[dim]See opencode_hybrid/README.md for the full hybrid walkthrough.[/dim]",
        title="🚦 RelayCoder Proxy",
        border_style="cyan",
    ))

    run(host=host, port=port, log_level=log_level)


# ── Entry point ───────────────────────────────────────────────

def main():
    cli()


if __name__ == "__main__":
    main()
