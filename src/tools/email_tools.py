"""Module 4: Email Dispatch & Asynchronous Reply Monitoring Daemon."""

from __future__ import annotations

import email
import imaplib
import queue
import smtplib
import threading
import time
import uuid
import winsound
from dataclasses import dataclass, field
from email.header import decode_header
from email.message import EmailMessage
from pathlib import Path
from typing import Dict, List, Optional

from pydantic import BaseModel, Field

from src.config import CONFIG
from src.tool_registry import REGISTRY, ToolResult

# Thread-safe queue consumed by the CLI to display live reply banners
ALERT_QUEUE: queue.Queue[Dict[str, str]] = queue.Queue()


@dataclass
class EmailWatcher:
    watcher_id: str
    from_email: str
    subject_contains: str
    started_at: str
    active: bool = True
    last_checked: str = ""
    stop_event: threading.Event = field(default_factory=threading.Event)


WATCHERS: Dict[str, EmailWatcher] = {}


def _trigger_windows_toast(title: str, body: str) -> None:
    """Show a native Windows toast notification and play a chime."""
    try:
        winsound.MessageBeep(winsound.MB_ICONASTERISK)
    except Exception:
        pass
    try:
        from windows_toasts import Toast, WindowsToaster

        toaster = WindowsToaster("LocalHermesAgent")
        toast = Toast()
        toast.text_fields = [title, body[:200]]
        toaster.show_toast(toast)
    except Exception:
        pass


def _decode_mime_header(raw: Optional[str]) -> str:
    if not raw:
        return ""
    parts = decode_header(raw)
    out = []
    for chunk, enc in parts:
        if isinstance(chunk, bytes):
            out.append(chunk.decode(enc or "utf-8", errors="replace"))
        else:
            out.append(chunk)
    return "".join(out)


def _watcher_loop(w: EmailWatcher, poll_sec: int) -> None:
    """Background daemon polling IMAP for a reply from target sender."""
    seen_uids: set[bytes] = set()
    # Snapshot existing messages so we only alert on NEW replies
    try:
        with imaplib.IMAP4_SSL(CONFIG.imap_host, CONFIG.imap_port) as mail:
            mail.login(CONFIG.email_address, CONFIG.email_app_password)
            mail.select("INBOX")
            status, data = mail.search(None, "FROM", f'"{w.from_email}"')
            if status == "OK" and data and data[0]:
                seen_uids.update(data[0].split())
    except Exception:
        pass

    while not w.stop_event.is_set():
        w.stop_event.wait(poll_sec)
        if w.stop_event.is_set():
            break
        w.last_checked = time.strftime("%H:%M:%S")
        try:
            with imaplib.IMAP4_SSL(CONFIG.imap_host, CONFIG.imap_port) as mail:
                mail.login(CONFIG.email_address, CONFIG.email_app_password)
                mail.select("INBOX")
                status, data = mail.search(None, "FROM", f'"{w.from_email}"')
                if status != "OK" or not data or not data[0]:
                    continue
                uids = data[0].split()
                new_uids = [u for u in uids if u not in seen_uids]
                for uid in new_uids:
                    seen_uids.add(uid)
                    _, msg_data = mail.fetch(uid, "(RFC822)")
                    raw_email = msg_data[0][1]
                    msg = email.message_from_bytes(raw_email)
                    subj = _decode_mime_header(msg.get("Subject"))
                    if w.subject_contains and w.subject_contains.lower() not in subj.lower():
                        continue
                    body_preview = ""
                    if msg.is_multipart():
                        for part in msg.walk():
                            if part.get_content_type() == "text/plain":
                                payload = part.get_payload(decode=True)
                                if payload:
                                    body_preview = payload.decode("utf-8", errors="replace")[:500]
                                    break
                    else:
                        payload = msg.get_payload(decode=True)
                        if payload:
                            body_preview = payload.decode("utf-8", errors="replace")[:500]

                    alert = {
                        "watcher_id": w.watcher_id,
                        "from": w.from_email,
                        "subject": subj,
                        "preview": body_preview.strip(),
                        "time": time.strftime("%H:%M:%S"),
                    }
                    ALERT_QUEUE.put(alert)
                    _trigger_windows_toast(
                        f"Email Reply from {w.from_email}",
                        f"{subj}: {body_preview.strip()}",
                    )
                    w.active = False
                    w.stop_event.set()
                    break
        except Exception:
            continue


# ---------------------------------------------------------------------------
# 1. Send Email with Attachments
# ---------------------------------------------------------------------------
class SendEmailArgs(BaseModel):
    to_email: str = Field(description="Recipient email address.")
    subject: str = Field(description="Email subject line.")
    body: str = Field(description="Plain text email body.")
    attachments: Optional[List[str]] = Field(
        default=None, description="Optional list of local file paths to attach."
    )


@REGISTRY.register(
    name="send_email",
    description="Send an email with optional local file attachments via configured SMTP/Gmail.",
    category="email",
    args_schema=SendEmailArgs,
    requires_confirm=True,
)
def send_email(args: SendEmailArgs) -> ToolResult:
    if not CONFIG.email_configured:
        return ToolResult(
            ok=False,
            summary="Email credentials are not configured in .env (EMAIL_ADDRESS / EMAIL_APP_PASSWORD).",
            error="Set EMAIL_ADDRESS and EMAIL_APP_PASSWORD in LocalHermesAgent/.env to enable SMTP.",
        )

    msg = EmailMessage()
    msg["From"] = CONFIG.email_address
    msg["To"] = args.to_email
    msg["Subject"] = args.subject
    msg.set_content(args.body)

    attached = []
    for raw_path in args.attachments or []:
        p = Path(raw_path)
        if not p.exists() or not p.is_file():
            return ToolResult(
                ok=False,
                summary=f"Attachment not found: {p}",
                error=f"File does not exist: {p}",
            )
        msg.add_attachment(
            p.read_bytes(),
            maintype="application",
            subtype="octet-stream",
            filename=p.name,
        )
        attached.append(p.name)

    with smtplib.SMTP(CONFIG.smtp_host, CONFIG.smtp_port, timeout=30) as server:
        server.starttls()
        server.login(CONFIG.email_address, CONFIG.email_app_password)
        server.send_message(msg)

    return ToolResult(
        ok=True,
        summary=f"Email sent to {args.to_email} (attachments: {attached or 'none'}).",
        data={"to": args.to_email, "subject": args.subject, "attachments": attached},
    )


# ---------------------------------------------------------------------------
# 2. Watch for Email Reply
# ---------------------------------------------------------------------------
class WatchReplyArgs(BaseModel):
    from_email: str = Field(description="Email address to watch for a reply from.")
    subject_contains: str = Field(
        default="", description="Optional substring the reply subject should contain."
    )
    poll_interval_sec: int = Field(
        default=45, ge=15, le=300, description="Polling interval in seconds."
    )


@REGISTRY.register(
    name="watch_email_reply",
    description="Start a background daemon that watches for an email reply and triggers a Windows toast + CLI alert when it arrives.",
    category="email",
    args_schema=WatchReplyArgs,
)
def watch_email_reply(args: WatchReplyArgs) -> ToolResult:
    if not CONFIG.email_configured:
        return ToolResult(
            ok=False,
            summary="IMAP email watcher requires EMAIL_ADDRESS and EMAIL_APP_PASSWORD in .env.",
            error="Missing email credentials in .env.",
        )
    wid = str(uuid.uuid4())[:8]
    watcher = EmailWatcher(
        watcher_id=wid,
        from_email=args.from_email,
        subject_contains=args.subject_contains,
        started_at=time.strftime("%H:%M:%S"),
    )
    WATCHERS[wid] = watcher
    t = threading.Thread(
        target=_watcher_loop, args=(watcher, args.poll_interval_sec), daemon=True
    )
    t.start()
    return ToolResult(
        ok=True,
        summary=f"Started background reply watcher [{wid}] for {args.from_email} (every {args.poll_interval_sec}s).",
        data={"watcher_id": wid, "from_email": args.from_email},
    )
