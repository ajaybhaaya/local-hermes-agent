"""Strict Pydantic-backed Tool Registry for Ollama structured tool calling."""

from __future__ import annotations

import json
import traceback
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Type

from pydantic import BaseModel, ValidationError


@dataclass
class ToolResult:
    """Unambiguous structured observation returned by every tool."""

    ok: bool
    summary: str
    data: Any = None
    error: Optional[str] = None

    def to_tool_message(self) -> str:
        payload: Dict[str, Any] = {
            "ok": self.ok,
            "summary": self.summary,
        }
        if self.data is not None:
            payload["data"] = self.data
        if self.error:
            payload["error"] = self.error
        return json.dumps(payload, ensure_ascii=False, default=str)


@dataclass
class RegisteredTool:
    name: str
    description: str
    category: str
    args_schema: Type[BaseModel]
    func: Callable[..., ToolResult]
    requires_confirm: bool = False

    def to_ollama_tool(self) -> Dict[str, Any]:
        schema = self.args_schema.model_json_schema()
        # Clean Pydantic metadata that some local models don't need
        schema.pop("title", None)
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": schema,
            },
        }


class ToolRegistry:
    """Central registry for all desktop, browser, email, WhatsApp, and OS tools."""

    def __init__(self) -> None:
        self._tools: Dict[str, RegisteredTool] = {}

    def register(
        self,
        *,
        name: str,
        description: str,
        category: str,
        args_schema: Type[BaseModel],
        requires_confirm: bool = False,
    ) -> Callable[[Callable[..., ToolResult]], Callable[..., ToolResult]]:
        def decorator(func: Callable[..., ToolResult]) -> Callable[..., ToolResult]:
            self._tools[name] = RegisteredTool(
                name=name,
                description=description,
                category=category,
                args_schema=args_schema,
                func=func,
                requires_confirm=requires_confirm,
            )
            return func

        return decorator

    def get(self, name: str) -> Optional[RegisteredTool]:
        return self._tools.get(name)

    def all_tools(self) -> List[RegisteredTool]:
        return list(self._tools.values())

    def ollama_tools(self) -> List[Dict[str, Any]]:
        return [t.to_ollama_tool() for t in self._tools.values()]

    def execute(self, name: str, raw_args: Dict[str, Any]) -> ToolResult:
        tool = self._tools.get(name)
        if not tool:
            return ToolResult(
                ok=False,
                summary=f"Unknown tool '{name}'.",
                error=f"Tool '{name}' is not registered.",
            )
        try:
            validated = tool.args_schema(**(raw_args or {}))
        except ValidationError as exc:
            return ToolResult(
                ok=False,
                summary=f"Invalid arguments for '{name}'.",
                error=str(exc),
            )
        try:
            return tool.func(validated)
        except Exception as exc:
            return ToolResult(
                ok=False,
                summary=f"Tool '{name}' raised an unexpected error: {exc}",
                error=traceback.format_exc(limit=4),
            )


REGISTRY = ToolRegistry()
