"""Phase 5: End-to-End Verification Suite for LocalHermesAgent."""

from __future__ import annotations

import src.tools  # noqa: F401
from src.cli import _render_hud
from src.orchestrator import AgentOrchestrator
from src.tool_registry import REGISTRY


def test_registry_loaded_all_modules() -> None:
    names = {t.name for t in REGISTRY.all_tools()}
    expected = {
        "control_bluetooth",
        "control_wifi",
        "control_volume",
        "control_brightness",
        "take_screenshot",
        "get_system_telemetry",
        "manage_application",
        "gui_type_and_keys",
        "list_directory",
        "search_files",
        "read_file_text",
        "move_or_rename_file",
        "save_report",
        "web_search",
        "open_and_extract_webpage",
        "download_pdf",
        "analyze_pdf_sections",
        "browser_open_and_search",
        "send_email",
        "watch_email_reply",
        "whatsapp_status",
        "send_whatsapp_message",
        "send_whatsapp_media",
    }
    assert expected.issubset(names)


def test_readonly_system_and_file_tools() -> None:
    bt = REGISTRY.execute("control_bluetooth", {"action": "status"})
    assert bt.ok, bt.error

    wifi = REGISTRY.execute("control_wifi", {"action": "status"})
    assert wifi.ok, wifi.error

    tel = REGISTRY.execute("get_system_telemetry", {})
    assert tel.ok and "ram_free_gb" in tel.data

    desk = REGISTRY.execute("list_directory", {"path": "Desktop"})
    assert desk.ok and len(desk.data["items"]) > 0


def test_cli_hud_renders_cleanly() -> None:
    panel = _render_hud()
    assert panel is not None


def test_ollama_orchestrator_end_to_end() -> None:
    orch = AgentOrchestrator()
    models = orch.list_local_models()
    assert any("qwen3.5:4b" in m["name"] for m in models)

    reply = orch.run_turn(
        "Check my current system telemetry (RAM and CPU) and list the files on my Desktop."
    )
    assert reply and len(reply) > 20
