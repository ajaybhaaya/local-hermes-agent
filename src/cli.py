"""Phase 4: Hermes-Inspired Interactive Terminal User Interface (CLI)."""

from __future__ import annotations

import os
import sys
import time
from typing import Any, Dict, List

import psutil
from prompt_toolkit import PromptSession
from prompt_toolkit.history import FileHistory
from rich import box
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from src.config import CONFIG
from src.orchestrator import AgentOrchestrator, OrchestratorCallbacks, StepItem
from src.tool_registry import REGISTRY, ToolResult
from src.tools.email_tools import ALERT_QUEUE, WATCHERS

# Force UTF-8 on Windows console to prevent cp1252 encoding crashes
if sys.platform == "win32":
    os.system("chcp 65001 > nul")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")

console = Console()


def _drain_alerts() -> None:
    """Print any background email reply notifications."""
    while not ALERT_QUEUE.empty():
        alert = ALERT_QUEUE.get_nowait()
        body = (
            f"[bold yellow]From:[/bold yellow] {alert['from']}\n"
            f"[bold yellow]Subject:[/bold yellow] {alert['subject']}\n"
            f"[bold yellow]Time:[/bold yellow] {alert['time']}\n\n"
            f"{alert['preview']}"
        )
        console.print(
            Panel(
                body,
                title=f"[bold red]⚡ EMAIL REPLY RECEIVED (Watcher {alert['watcher_id']})[/bold red]",
                border_style="bright_yellow",
                box=box.DOUBLE,
            )
        )


def _render_hud() -> Panel:
    vm = psutil.virtual_memory()
    free_gb = round(vm.available / (1024**3), 2)
    total_gb = round(vm.total / (1024**3), 2)
    active_watchers = sum(1 for w in WATCHERS.values() if w.active)
    mode_color = "green" if CONFIG.mode == "FULL_AUTO" else "cyan"

    banner = Text()
    banner.append("HERMES LOCAL", style="bold bright_magenta")
    banner.append(" // ", style="dim")
    banner.append("AUTONOMOUS WINDOWS 11 DESKTOP AGENT\n", style="bold white")
    banner.append(f"Model: ", style="dim")
    banner.append(f"{CONFIG.primary_model}", style="bold bright_green")
    banner.append(f"  |  RAM Free: ", style="dim")
    banner.append(f"{free_gb}/{total_gb} GB", style="bold white")
    banner.append(f"  |  Tools: ", style="dim")
    banner.append(f"{len(REGISTRY.all_tools())}", style="bold white")
    banner.append(f"  |  Mode: ", style="dim")
    banner.append(f"{CONFIG.mode}", style=f"bold {mode_color}")
    banner.append(f"  |  Watchers: ", style="dim")
    banner.append(f"{active_watchers}", style="bold yellow" if active_watchers else "white")

    return Panel(banner, border_style="bright_magenta", box=box.ROUNDED, padding=(0, 2))


def _render_step_tree(steps: List[StepItem]) -> None:
    lines = []
    for idx, s in enumerate(steps, 1):
        if s.status == "done":
            icon = "[bold green][✓][/bold green]"
            suffix = f" [dim]({s.elapsed})[/dim]" if s.elapsed else ""
        elif s.status == "running":
            icon = "[bold yellow][⟳][/bold yellow]"
            suffix = " [yellow]...[/yellow]"
        elif s.status == "failed":
            icon = "[bold red][✗][/bold red]"
            suffix = f" [red]({s.elapsed})[/red]" if s.elapsed else ""
        else:
            icon = "[dim][ ][/dim]"
            suffix = ""
        lines.append(f"  {icon} Step {idx}: {s.title}{suffix}")
    console.print(Panel("\n".join(lines), title="[bold cyan]Execution Plan[/bold cyan]", border_style="cyan"))


def _handle_slash_command(cmd: str, orch: AgentOrchestrator) -> bool:
    """Handle /commands. Returns False if user requested /exit."""
    parts = cmd.strip().split()
    base = parts[0].lower()

    if base == "/exit":
        console.print("[bold magenta]Shutting down LocalHermesAgent. Logs saved.[/bold magenta]")
        return False

    if base == "/help":
        table = Table(title="Hermes Local Slash Commands", box=box.SIMPLE)
        table.add_column("Command", style="bold cyan")
        table.add_column("Description")
        table.add_row("/models [name]", "List local Ollama models or switch active brain (e.g. /models qwen2.5-coder:7b)")
        table.add_row("/tools", "Inspect all registered OS, file, browser, email, and WhatsApp tools")
        table.add_row("/mode auto | confirm", "Toggle FULL_AUTO vs SAFE_CONFIRM (asks [y/N] before external sends)")
        table.add_row("/watchers", "View or cancel (/watchers cancel <id>) background email reply monitors")
        table.add_row("/status", "Show live CPU/RAM usage and recent task history")
        table.add_row("/clear", "Reset conversation memory while keeping background watchers alive")
        table.add_row("/exit", "Cleanly exit the agent")
        console.print(table)
        return True

    if base == "/models":
        if len(parts) > 1:
            CONFIG.primary_model = parts[1]
            console.print(f"[bold green]Switched active Ollama model to: {CONFIG.primary_model}[/bold green]")
            return True
        models = orch.list_local_models()
        table = Table(title="Local Ollama Models", box=box.ROUNDED)
        table.add_column("Model", style="bold green")
        table.add_column("Size (GB)")
        table.add_column("Params")
        table.add_column("Quant")
        table.add_column("Active")
        for m in models:
            active = "★" if m["name"] == CONFIG.primary_model else ""
            table.add_row(m["name"], str(m["size_gb"]), m["params"], m["quant"], active)
        console.print(table)
        console.print("[dim]Switch anytime with: /models <model_name>[/dim]")
        return True

    if base == "/tools":
        table = Table(title=f"Registered Tools ({len(REGISTRY.all_tools())})", box=box.ROUNDED)
        table.add_column("Category", style="cyan")
        table.add_column("Tool Name", style="bold white")
        table.add_column("Gate", style="yellow")
        table.add_column("Description")
        for t in sorted(REGISTRY.all_tools(), key=lambda x: (x.category, x.name)):
            gate = "CONFIRM" if t.requires_confirm else "AUTO"
            table.add_row(t.category, t.name, gate, t.description[:75])
        console.print(table)
        return True

    if base == "/mode":
        if len(parts) > 1 and parts[1].lower() in ("auto", "full_auto"):
            CONFIG.mode = "FULL_AUTO"
        elif len(parts) > 1 and parts[1].lower() in ("confirm", "safe_confirm"):
            CONFIG.mode = "SAFE_CONFIRM"
        console.print(f"[bold cyan]Execution mode is now: {CONFIG.mode}[/bold cyan]")
        return True

    if base == "/watchers":
        if len(parts) == 3 and parts[1].lower() == "cancel":
            wid = parts[2]
            if wid in WATCHERS:
                WATCHERS[wid].active = False
                WATCHERS[wid].stop_event.set()
                console.print(f"[yellow]Cancelled watcher {wid}.[/yellow]")
            else:
                console.print(f"[red]Watcher {wid} not found.[/red]")
            return True
        table = Table(title="Background Email Reply Watchers", box=box.ROUNDED)
        table.add_column("ID", style="cyan")
        table.add_column("From")
        table.add_column("Subject Filter")
        table.add_column("Status")
        table.add_column("Last Checked")
        for w in WATCHERS.values():
            table.add_row(
                w.watcher_id,
                w.from_email,
                w.subject_contains or "*",
                "ACTIVE" if w.active else "DONE/STOPPED",
                w.last_checked or "-",
            )
        console.print(table)
        return True

    if base == "/status":
        vm = psutil.virtual_memory()
        cpu = psutil.cpu_percent(interval=0.2)
        console.print(
            Panel(
                f"CPU: {cpu}% | RAM Free: {round(vm.available/(1024**3),2)}/{round(vm.total/(1024**3),2)} GB | "
                f"Tasks Run This Session: {len(orch.task_history)} | Email Configured: {CONFIG.email_configured}",
                title="System Status",
                border_style="green",
            )
        )
        return True

    if base == "/clear":
        orch.reset()
        console.print("[green]Conversation context cleared (watchers preserved).[/green]")
        return True

    console.print(f"[red]Unknown command '{base}'. Type /help for options.[/red]")
    return True


def main() -> None:
    console.clear()
    console.print(_render_hud())
    console.print("[dim]Type a multi-step instruction or /help for commands.[/dim]\n")

    orch = AgentOrchestrator()
    session = PromptSession(history=FileHistory(str(CONFIG.logs_dir / ".cli_history")))

    while True:
        _drain_alerts()
        try:
            user_input = session.prompt("hermes> ").strip()
        except (EOFError, KeyboardInterrupt):
            console.print("\n[magenta]Goodbye.[/magenta]")
            break

        if not user_input:
            continue
        if user_input.startswith("/"):
            if not _handle_slash_command(user_input, orch):
                break
            continue

        def on_plan(steps: List[StepItem]) -> None:
            _render_step_tree(steps)

        def on_tool_call(name: str, args: Dict[str, Any]) -> None:
            preview = ", ".join(f"{k}={repr(v)[:45]}" for k, v in (args or {}).items())
            console.print(f"  [bold blue]→ {name}[/bold blue]({preview})")

        def on_tool_result(name: str, res: ToolResult, elapsed: float) -> None:
            tag = "[green]OK[/green]" if res.ok else "[red]ERR[/red]"
            console.print(f"    [{tag}] ({elapsed}s) {res.summary}")

        def on_confirm(name: str, args: Dict[str, Any]) -> bool:
            console.print(
                Panel(
                    f"[bold yellow]Tool:[/bold yellow] {name}\n[bold yellow]Args:[/bold yellow] {args}",
                    title="[bold red]SAFE_CONFIRM GATE[/bold red]",
                    border_style="yellow",
                )
            )
            ans = console.input("[bold yellow]Approve external action? [y/N]: [/bold yellow]").strip().lower()
            return ans in ("y", "yes")

        cb = OrchestratorCallbacks(
            on_plan=on_plan,
            on_tool_call=on_tool_call,
            on_tool_result=on_tool_result,
            on_confirm=on_confirm,
        )

        with console.status("[bold cyan]Thinking & executing...[/bold cyan]", spinner="dots"):
            reply = orch.run_turn(user_input, cb=cb)

        console.print(Panel(Markdown(reply), title="[bold green]Hermes Response[/bold green]", border_style="green"))
        _drain_alerts()


if __name__ == "__main__":
    main()
