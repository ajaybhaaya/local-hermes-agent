"""Module 6: Multi-Step Sequential Orchestrator & Memory State."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

import ollama

from src.config import CONFIG
from src.tool_registry import REGISTRY, ToolResult
import src.tools  # noqa: F401 - registers all tools


SYSTEM_PROMPT = """You are HERMES LOCAL, an autonomous Windows 11 desktop AI agent powered by local Ollama.
You have real tools to control Windows hardware (Bluetooth, Wi-Fi, volume, brightness, apps, screenshots, GUI keyboard input),
manage local files & PDFs, search the web/arXiv/YouTube in a visible maximized browser (Brave/Chrome/Edge), send emails & watch for replies,
and send WhatsApp messages/media.

OPERATING RULES:
1. Break complex multi-step requests into sequential tool calls. Pass exact file paths and outputs from earlier tools into later tools.
2. NEVER narrate future actions (like "Now I'll navigate to..." or "Next I will...") without calling a tool. Call the actual tool immediately!
3. When the user asks to open Brave, Chrome, or Edge and search Google/YouTube or open a website on screen, ALWAYS use `browser_open_and_search` (it opens the browser maximized, searches, and can even play the first YouTube video). Do NOT just call `manage_application` and stop.
4. For research reports: use `web_search` (prefer `source="arxiv"`), then `download_pdf`, then `analyze_pdf_sections`, then `save_report` to save a structured Markdown report in Desktop/Reports.
5. Never fabricate file paths, tool outputs, or confirmations. Only report what tools actually returned after ALL steps are complete."""


@dataclass
class StepItem:
    title: str
    status: str = "pending"  # pending | running | done | failed
    elapsed: str = ""
    detail: str = ""


@dataclass
class OrchestratorCallbacks:
    on_plan: Optional[Callable[[List[StepItem]], None]] = None
    on_step_update: Optional[Callable[[List[StepItem]], None]] = None
    on_tool_call: Optional[Callable[[str, Dict[str, Any]], None]] = None
    on_tool_result: Optional[Callable[[str, ToolResult, float], None]] = None
    on_confirm: Optional[Callable[[str, Dict[str, Any]], bool]] = None
    on_status: Optional[Callable[[str], None]] = None


class AgentOrchestrator:
    """Plan-Execute-Observe-Verify loop with Ollama tool calling and persistent logs."""

    def __init__(self) -> None:
        self.client = ollama.Client(host=CONFIG.ollama_base_url)
        self.history: List[Dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]
        self.task_history: List[Dict[str, Any]] = []

    def reset(self) -> None:
        self.history = [{"role": "system", "content": SYSTEM_PROMPT}]

    def list_local_models(self) -> List[Dict[str, Any]]:
        resp = self.client.list()
        models = []
        for m in resp.get("models", []):
            name = m.get("model") or m.get("name", "")
            size_gb = round((m.get("size", 0) or 0) / (1024**3), 2)
            details = m.get("details", {}) or {}
            models.append(
                {
                    "name": name,
                    "size_gb": size_gb,
                    "params": details.get("parameter_size", ""),
                    "quant": details.get("quantization_level", ""),
                }
            )
        return models

    def _chat(
        self,
        messages: List[Dict[str, Any]],
        *,
        tools: Optional[List[Dict[str, Any]]] = None,
        fmt: Optional[str] = None,
        temperature: float = 0.2,
    ) -> Dict[str, Any]:
        """Call Ollama with hardware-aware context and thinking-mode control."""
        kwargs: Dict[str, Any] = {
            "model": CONFIG.primary_model,
            "messages": messages,
            "options": {"num_ctx": CONFIG.num_ctx, "temperature": temperature},
        }
        if tools is not None:
            kwargs["tools"] = tools
        if fmt is not None:
            kwargs["format"] = fmt
        if "qwen3" in CONFIG.primary_model.lower():
            kwargs["think"] = False
        return self.client.chat(**kwargs)

    def _decompose_plan(self, user_prompt: str) -> List[StepItem]:
        """Ask the local model for a quick 2-6 step execution checklist."""
        try:
            resp = self._chat(
                [
                    {
                        "role": "system",
                        "content": (
                            "Decompose the user's request into 2 to 6 short imperative steps. "
                            'Return ONLY valid JSON: {"steps": ["Step 1...", "Step 2..."]}.'
                        ),
                    },
                    {"role": "user", "content": user_prompt},
                ],
                fmt="json",
                temperature=0.1,
            )
            raw = resp["message"]["content"]
            parsed = json.loads(raw)
            steps = [StepItem(title=str(s)[:80]) for s in parsed.get("steps", []) if s]
            if steps:
                return steps[:6]
        except Exception:
            pass
        return [StepItem(title="Analyze request & execute tools")]

    def _trim_history(self) -> None:
        """Keep conversation history compact for 8192-ctx local inference."""
        if len(self.history) > 18:
            self.history = [self.history[0]] + self.history[-14:]

    def run_turn(
        self,
        user_prompt: str,
        cb: Optional[OrchestratorCallbacks] = None,
        max_iters: int = 12,
    ) -> str:
        cb = cb or OrchestratorCallbacks()
        if cb.on_status:
            cb.on_status(f"Planning with {CONFIG.primary_model}...")

        plan = self._decompose_plan(user_prompt)
        if cb.on_plan:
            cb.on_plan(plan)

        self.history.append({"role": "user", "content": user_prompt})
        self._trim_history()

        tools_schema = REGISTRY.ollama_tools()
        step_idx = 0
        final_answer = ""
        last_nonempty_content = ""
        nudges_used = 0
        tool_calls_made = 0

        for _ in range(max_iters):
            if step_idx < len(plan) and plan[step_idx].status == "pending":
                plan[step_idx].status = "running"
                if cb.on_step_update:
                    cb.on_step_update(plan)

            t0 = time.perf_counter()
            resp = self._chat(
                self.history,
                tools=tools_schema,
                temperature=0.2,
            )
            msg = resp["message"]
            tool_calls = msg.get("tool_calls") or []
            content_text = (msg.get("content", "") or "").strip()
            if content_text:
                last_nonempty_content = content_text
            assistant_entry: Dict[str, Any] = {
                "role": "assistant",
                "content": content_text,
            }
            if tool_calls:
                assistant_entry["tool_calls"] = tool_calls
            self.history.append(assistant_entry)

            if not tool_calls:
                looks_like_narration = any(
                    phrase in content_text.lower()
                    for phrase in ("now i'll", "now i will", "next, i'll", "next i will", "i will now")
                )
                needs_nudge = looks_like_narration or (
                    not content_text and tool_calls_made > 0 and step_idx < len(plan)
                )
                if needs_nudge and nudges_used < 2:
                    nudges_used += 1
                    self.history.append(
                        {
                            "role": "user",
                            "content": (
                                "Do NOT narrate future steps. If any part of my request is not yet done, "
                                "call the next tool right now. If everything is genuinely finished, summarize "
                                "only what you already completed."
                            ),
                        }
                    )
                    continue

                final_answer = content_text or last_nonempty_content or "Task completed."
                for s in plan:
                    if s.status in ("pending", "running"):
                        s.status = "done" if tool_calls_made > 0 or len(plan) == 1 else "skipped"
                if cb.on_step_update:
                    cb.on_step_update(plan)
                break

            for tc in tool_calls:
                tool_calls_made += 1
                fn = tc.get("function", {})
                t_name = fn.get("name", "")
                t_args = fn.get("arguments", {})
                if isinstance(t_args, str):
                    try:
                        t_args = json.loads(t_args)
                    except json.JSONDecodeError:
                        t_args = {}

                if cb.on_tool_call:
                    cb.on_tool_call(t_name, t_args)

                reg_tool = REGISTRY.get(t_name)
                if (
                    reg_tool
                    and reg_tool.requires_confirm
                    and CONFIG.mode == "SAFE_CONFIRM"
                    and cb.on_confirm
                ):
                    approved = cb.on_confirm(t_name, t_args)
                    if not approved:
                        result = ToolResult(
                            ok=False,
                            summary=f"Action '{t_name}' cancelled by user in SAFE_CONFIRM mode.",
                            error="User declined confirmation.",
                        )
                        if cb.on_tool_result:
                            cb.on_tool_result(t_name, result, 0.0)
                        self.history.append({"role": "tool", "content": result.to_tool_message()})
                        continue

                # Execute with up to 2 retries on transient failures
                t_start = time.perf_counter()
                result = REGISTRY.execute(t_name, t_args)
                attempts = 0
                while not result.ok and attempts < 2 and "cancelled" not in (result.error or "").lower():
                    attempts += 1
                    time.sleep(0.8)
                    result = REGISTRY.execute(t_name, t_args)

                elapsed = round(time.perf_counter() - t_start, 2)
                if cb.on_tool_result:
                    cb.on_tool_result(t_name, result, elapsed)

                self.history.append({"role": "tool", "content": result.to_tool_message()})

                if step_idx < len(plan):
                    plan[step_idx].status = "done" if result.ok else "failed"
                    plan[step_idx].elapsed = f"{elapsed}s"
                    plan[step_idx].detail = result.summary
                    if cb.on_step_update:
                        cb.on_step_update(plan)
                    step_idx += 1

        if not final_answer:
            final_answer = "Reached maximum reasoning iterations. Check tool logs above."

        log_entry = {
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            "model": CONFIG.primary_model,
            "mode": CONFIG.mode,
            "prompt": user_prompt,
            "steps": [{"title": s.title, "status": s.status, "elapsed": s.elapsed} for s in plan],
            "response_preview": final_answer[:300],
        }
        self.task_history.append(log_entry)
        try:
            with (CONFIG.logs_dir / "session_history.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(log_entry, ensure_ascii=False) + "\n")
        except Exception:
            pass

        return final_answer
