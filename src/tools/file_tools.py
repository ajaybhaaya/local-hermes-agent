"""Module 2: Local File System Management & Document Synthesis."""

from __future__ import annotations

import os
import re
import shutil
import time
from pathlib import Path
from typing import Optional

import pymupdf
from pydantic import BaseModel, Field

from src.config import CONFIG
from src.tool_registry import REGISTRY, ToolResult

SHORTCUT_DIRS = {
    "desktop": Path.home() / "Desktop",
    "downloads": Path.home() / "Downloads",
    "documents": Path.home() / "Documents",
    "reports": CONFIG.reports_dir,
    "research": CONFIG.research_dir,
    "agentresearch": CONFIG.research_dir,
    "userprofile": Path.home(),
}


def resolve_user_path(raw_path: str) -> Path:
    """Resolve friendly shortcuts like 'Desktop', 'Reports', or full Windows paths."""
    cleaned = raw_path.strip().strip('"').strip("'")
    low = cleaned.lower()
    if low in SHORTCUT_DIRS:
        return SHORTCUT_DIRS[low]
    for prefix, base in SHORTCUT_DIRS.items():
        if low.startswith(prefix + "\\") or low.startswith(prefix + "/"):
            rel = cleaned[len(prefix) + 1 :]
            return base / rel
    return Path(os.path.expandvars(os.path.expanduser(cleaned)))


# ---------------------------------------------------------------------------
# 1. List Directory
# ---------------------------------------------------------------------------
class ListDirArgs(BaseModel):
    path: str = Field(
        default="Desktop",
        description="Directory path or shortcut ('Desktop', 'Downloads', 'Documents', 'Reports', 'AgentResearch').",
    )
    pattern: str = Field(default="*", description="Glob pattern, e.g., '*.pdf'.")


@REGISTRY.register(
    name="list_directory",
    description="List files and subdirectories in a local folder (supports shortcuts like 'Desktop', 'Downloads', 'Reports').",
    category="files",
    args_schema=ListDirArgs,
)
def list_directory(args: ListDirArgs) -> ToolResult:
    target = resolve_user_path(args.path)
    if not target.exists() or not target.is_dir():
        return ToolResult(ok=False, summary=f"Directory not found: {target}")

    items = []
    for entry in sorted(target.glob(args.pattern), key=lambda p: (not p.is_dir(), p.name.lower()))[:60]:
        items.append(
            {
                "name": entry.name,
                "type": "dir" if entry.is_dir() else "file",
                "size_kb": round(entry.stat().st_size / 1024, 1) if entry.is_file() else None,
                "path": str(entry),
            }
        )
    return ToolResult(
        ok=True,
        summary=f"Listed {len(items)} items in {target}.",
        data={"directory": str(target), "items": items},
    )


# ---------------------------------------------------------------------------
# 2. Search Files
# ---------------------------------------------------------------------------
class SearchFilesArgs(BaseModel):
    query: str = Field(description="Case-insensitive substring or filename pattern to search for.")
    root: str = Field(default="Desktop", description="Root directory or shortcut to search inside.")


@REGISTRY.register(
    name="search_files",
    description="Search for files matching a query across Desktop, Downloads, Documents, or a specified folder.",
    category="files",
    args_schema=SearchFilesArgs,
)
def search_files(args: SearchFilesArgs) -> ToolResult:
    root = resolve_user_path(args.root)
    if not root.exists():
        return ToolResult(ok=False, summary=f"Search root does not exist: {root}")

    q = args.query.lower()
    matches = []
    for dirpath, _, filenames in os.walk(root):
        if any(skip in dirpath for skip in ("\\node_modules", "\\.venv", "\\.git", "\\AppData")):
            continue
        for fname in filenames:
            if q in fname.lower():
                full = Path(dirpath) / fname
                matches.append({"name": fname, "path": str(full)})
                if len(matches) >= 30:
                    break
        if len(matches) >= 30:
            break

    return ToolResult(
        ok=True,
        summary=f"Found {len(matches)} matching files for '{args.query}' in {root}.",
        data={"matches": matches},
    )


# ---------------------------------------------------------------------------
# 3. Read File / PDF Text
# ---------------------------------------------------------------------------
class ReadFileArgs(BaseModel):
    path: str = Field(description="Path to the file (.txt, .md, .csv, .json, .py, .pdf).")
    page_start: int = Field(default=1, ge=1, description="For PDFs: starting 1-based page number.")
    page_end: Optional[int] = Field(default=None, description="For PDFs: ending 1-based page number.")
    max_chars: int = Field(default=9000, ge=500, le=20000, description="Max characters to return.")


@REGISTRY.register(
    name="read_file_text",
    description="Read text from a local text/markdown/CSV/code file or extract pages from a PDF.",
    category="files",
    args_schema=ReadFileArgs,
)
def read_file_text(args: ReadFileArgs) -> ToolResult:
    target = resolve_user_path(args.path)
    if not target.exists() or not target.is_file():
        return ToolResult(ok=False, summary=f"File not found: {target}")

    if target.suffix.lower() == ".pdf":
        doc = pymupdf.open(target)
        total_pages = len(doc)
        start_idx = max(0, args.page_start - 1)
        end_idx = min(total_pages, args.page_end or (start_idx + 5))
        chunks = []
        for idx in range(start_idx, end_idx):
            chunks.append(f"--- Page {idx + 1}/{total_pages} ---\n{doc[idx].get_text('text')}")
        text = "\n".join(chunks)[: args.max_chars]
        return ToolResult(
            ok=True,
            summary=f"Extracted pages {start_idx + 1}-{end_idx} of {total_pages} from {target.name}.",
            data={"path": str(target), "total_pages": total_pages, "content": text},
        )

    content = target.read_text(encoding="utf-8", errors="replace")[: args.max_chars]
    return ToolResult(
        ok=True,
        summary=f"Read {len(content)} chars from {target.name}.",
        data={"path": str(target), "content": content},
    )


# ---------------------------------------------------------------------------
# 4. Move / Rename File
# ---------------------------------------------------------------------------
class MoveFileArgs(BaseModel):
    src: str = Field(description="Source file path.")
    dst: str = Field(description="Destination file or directory path.")


@REGISTRY.register(
    name="move_or_rename_file",
    description="Move or rename a local file.",
    category="files",
    args_schema=MoveFileArgs,
)
def move_or_rename_file(args: MoveFileArgs) -> ToolResult:
    src = resolve_user_path(args.src)
    dst = resolve_user_path(args.dst)
    if not src.exists():
        return ToolResult(ok=False, summary=f"Source not found: {src}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    final_dst = shutil.move(str(src), str(dst))
    return ToolResult(
        ok=True,
        summary=f"Moved '{src.name}' to '{final_dst}'.",
        data={"src": str(src), "dst": str(final_dst)},
    )


# ---------------------------------------------------------------------------
# 5. Save Analytical Report
# ---------------------------------------------------------------------------
class SaveReportArgs(BaseModel):
    title: str = Field(description="Report title.")
    content_markdown: str = Field(description="Full structured Markdown report body.")
    filename: Optional[str] = Field(default=None, description="Optional filename (saved in Desktop/Reports).")


@REGISTRY.register(
    name="save_report",
    description="Save a structured Markdown analytical report into Desktop/Reports and return its exact file path.",
    category="files",
    args_schema=SaveReportArgs,
)
def save_report(args: SaveReportArgs) -> ToolResult:
    CONFIG.ensure_dirs()
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", args.title).strip("_")[:50] or "Report"
    ts = time.strftime("%Y%m%d_%H%M%S")
    fname = args.filename or f"{slug}_{ts}.md"
    if not fname.lower().endswith((".md", ".txt")):
        fname += ".md"
    out_path = CONFIG.reports_dir / Path(fname).name
    header = f"# {args.title}\n*Generated by LocalHermesAgent on {time.strftime('%Y-%m-%d %H:%M:%S')}*\n\n"
    body = args.content_markdown
    if not body.lstrip().startswith("#"):
        body = header + body
    out_path.write_text(body, encoding="utf-8")
    return ToolResult(
        ok=True,
        summary=f"Report saved to {out_path}",
        data={"path": str(out_path), "title": args.title, "bytes": out_path.stat().st_size},
    )
