"""Configuration and runtime state management for LocalHermesAgent."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


@dataclass
class AgentConfig:
    """Hardware-aware runtime configuration loaded from .env."""

    ollama_base_url: str = field(
        default_factory=lambda: os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
    )
    primary_model: str = field(
        default_factory=lambda: os.getenv("OLLAMA_PRIMARY_MODEL", "qwen3.5:4b")
    )
    fast_model: str = field(
        default_factory=lambda: os.getenv("OLLAMA_FAST_MODEL", "qwen2.5-coder:3b")
    )
    num_ctx: int = field(
        default_factory=lambda: int(os.getenv("OLLAMA_NUM_CTX", "4096"))
    )
    mode: Literal["SAFE_CONFIRM", "FULL_AUTO"] = field(
        default_factory=lambda: (
            "FULL_AUTO"
            if os.getenv("AGENT_MODE", "SAFE_CONFIRM").upper() == "FULL_AUTO"
            else "SAFE_CONFIRM"
        )
    )
    reports_dir: Path = field(
        default_factory=lambda: Path(
            os.getenv("REPORTS_DIR", str(Path.home() / "Desktop" / "Reports"))
        )
    )
    research_dir: Path = field(
        default_factory=lambda: Path(
            os.getenv("RESEARCH_DIR", str(Path.home() / "Downloads" / "AgentResearch"))
        )
    )
    chrome_profile_dir: Path = field(
        default_factory=lambda: Path(
            os.getenv("CHROME_PROFILE_DIR", str(BASE_DIR / "data" / "chrome_profile"))
        )
    )
    chrome_executable: str = field(
        default_factory=lambda: os.getenv(
            "CHROME_EXECUTABLE",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        )
    )
    logs_dir: Path = field(default_factory=lambda: BASE_DIR / "logs")

    # Email settings
    email_address: str = field(default_factory=lambda: os.getenv("EMAIL_ADDRESS", ""))
    email_app_password: str = field(
        default_factory=lambda: os.getenv("EMAIL_APP_PASSWORD", "")
    )
    smtp_host: str = field(
        default_factory=lambda: os.getenv("SMTP_HOST", "smtp.gmail.com")
    )
    smtp_port: int = field(
        default_factory=lambda: int(os.getenv("SMTP_PORT", "587"))
    )
    imap_host: str = field(
        default_factory=lambda: os.getenv("IMAP_HOST", "imap.gmail.com")
    )
    imap_port: int = field(
        default_factory=lambda: int(os.getenv("IMAP_PORT", "993"))
    )
    email_poll_interval_sec: int = field(
        default_factory=lambda: int(os.getenv("EMAIL_POLL_INTERVAL_SEC", "45"))
    )

    def ensure_dirs(self) -> None:
        self.reports_dir.mkdir(parents=True, exist_ok=True)
        (self.reports_dir / "screenshots").mkdir(parents=True, exist_ok=True)
        self.research_dir.mkdir(parents=True, exist_ok=True)
        self.chrome_profile_dir.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)

    @property
    def email_configured(self) -> bool:
        return bool(self.email_address and self.email_app_password)


CONFIG = AgentConfig()
CONFIG.ensure_dirs()
