"""Module 5: WhatsApp Automation via Persistent Chrome Profile."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from playwright.sync_api import sync_playwright
from pydantic import BaseModel, Field

from src.config import CONFIG
from src.tool_registry import REGISTRY, ToolResult


def _open_whatsapp_persistent(p, headless: bool = False):
    exe = CONFIG.chrome_executable if Path(CONFIG.chrome_executable).exists() else None
    kwargs = {
        "user_data_dir": str(CONFIG.chrome_profile_dir),
        "headless": headless,
        "args": ["--disable-blink-features=AutomationControlled"],
    }
    if exe:
        kwargs["executable_path"] = exe
    context = p.chromium.launch_persistent_context(**kwargs)
    page = context.pages[0] if context.pages else context.new_page()
    page.goto("https://web.whatsapp.com", timeout=45000, wait_until="domcontentloaded")
    return context, page


class WhatsAppStatusArgs(BaseModel):
    open_for_qr_if_needed: bool = Field(
        default=True,
        description="If not logged in, keep visible Chrome open for 45s so user can scan QR code.",
    )


@REGISTRY.register(
    name="whatsapp_status",
    description="Check if WhatsApp Web is logged in using the persistent Chrome profile (opens QR login if needed).",
    category="whatsapp",
    args_schema=WhatsAppStatusArgs,
)
def whatsapp_status(args: WhatsAppStatusArgs) -> ToolResult:
    with sync_playwright() as p:
        context, page = _open_whatsapp_persistent(p, headless=False)
        try:
            try:
                page.wait_for_selector("div[contenteditable='true'][data-tab='3']", timeout=15000)
                return ToolResult(ok=True, summary="WhatsApp Web is authenticated and ready.")
            except Exception:
                if args.open_for_qr_if_needed:
                    try:
                        page.wait_for_selector(
                            "div[contenteditable='true'][data-tab='3']", timeout=45000
                        )
                        return ToolResult(
                            ok=True, summary="WhatsApp Web QR scanned and authenticated."
                        )
                    except Exception:
                        pass
                return ToolResult(
                    ok=False,
                    summary="WhatsApp Web is not logged in yet. Scan the QR code in Chrome.",
                )
        finally:
            context.close()


class SendWhatsAppMessageArgs(BaseModel):
    contact: str = Field(description="Contact name as saved in WhatsApp or phone number.")
    message: str = Field(description="Text message to send.")


@REGISTRY.register(
    name="send_whatsapp_message",
    description="Send a WhatsApp text message to a contact via persistent WhatsApp Web session.",
    category="whatsapp",
    args_schema=SendWhatsAppMessageArgs,
    requires_confirm=True,
)
def send_whatsapp_message(args: SendWhatsAppMessageArgs) -> ToolResult:
    with sync_playwright() as p:
        context, page = _open_whatsapp_persistent(p, headless=False)
        try:
            search_box = page.wait_for_selector(
                "div[contenteditable='true'][data-tab='3']", timeout=25000
            )
            search_box.click()
            search_box.fill(args.contact)
            page.wait_for_timeout(1500)
            page.keyboard.press("Enter")
            page.wait_for_timeout(1000)

            msg_box = page.wait_for_selector(
                "div[contenteditable='true'][data-tab='10']", timeout=10000
            )
            msg_box.click()
            msg_box.fill(args.message)
            page.keyboard.press("Enter")
            page.wait_for_timeout(1200)
            return ToolResult(
                ok=True,
                summary=f"Sent WhatsApp message to '{args.contact}'.",
                data={"contact": args.contact, "message": args.message},
            )
        except Exception as exc:
            return ToolResult(
                ok=False,
                summary=f"Failed to send WhatsApp message to '{args.contact}'.",
                error=str(exc),
            )
        finally:
            context.close()


class SendWhatsAppMediaArgs(BaseModel):
    contact: str = Field(description="Contact name or phone number.")
    file_path: str = Field(description="Local path to image (.png/.jpg/.webp) or document (.pdf/.docx/.zip).")
    caption: str = Field(default="", description="Optional caption for the attachment.")


@REGISTRY.register(
    name="send_whatsapp_media",
    description="Send an image or document file to a WhatsApp contact with an optional caption.",
    category="whatsapp",
    args_schema=SendWhatsAppMediaArgs,
    requires_confirm=True,
)
def send_whatsapp_media(args: SendWhatsAppMediaArgs) -> ToolResult:
    p_file = Path(args.file_path)
    if not p_file.exists():
        return ToolResult(ok=False, summary=f"File not found: {p_file}")

    with sync_playwright() as p:
        context, page = _open_whatsapp_persistent(p, headless=False)
        try:
            search_box = page.wait_for_selector(
                "div[contenteditable='true'][data-tab='3']", timeout=25000
            )
            search_box.click()
            search_box.fill(args.contact)
            page.wait_for_timeout(1500)
            page.keyboard.press("Enter")
            page.wait_for_timeout(1000)

            attach_btn = page.wait_for_selector("button[title='Attach'], span[data-icon='plus']", timeout=10000)
            attach_btn.click()
            page.wait_for_timeout(600)

            is_image = p_file.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}
            input_sel = "input[accept*='image']" if is_image else "input[type='file']"
            file_input = page.locator(input_sel).first
            file_input.set_input_files(str(p_file))
            page.wait_for_timeout(1500)

            if args.caption:
                cap_box = page.locator("div[contenteditable='true']").last
                cap_box.click()
                cap_box.fill(args.caption)

            page.keyboard.press("Enter")
            page.wait_for_timeout(2000)
            return ToolResult(
                ok=True,
                summary=f"Sent '{p_file.name}' to '{args.contact}' on WhatsApp.",
                data={"contact": args.contact, "file": str(p_file)},
            )
        except Exception as exc:
            return ToolResult(
                ok=False,
                summary=f"Failed to send media '{p_file.name}' to '{args.contact}'.",
                error=str(exc),
            )
        finally:
            context.close()
