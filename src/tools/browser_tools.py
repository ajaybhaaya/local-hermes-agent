"""Module 3: Autonomous Browser Research, Scraping & Paper Analysis."""

from __future__ import annotations

import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Literal, Optional

import pymupdf
import httpx
from bs4 import BeautifulSoup
from playwright.sync_api import sync_playwright
from pydantic import BaseModel, Field

from src.config import CONFIG
from src.tool_registry import REGISTRY, ToolResult


def _launch_browser_context(p, visible: bool = False):
    """Launch Playwright using installed Google Chrome if present, else Chromium."""
    exe = CONFIG.chrome_executable if Path(CONFIG.chrome_executable).exists() else None
    launch_kwargs = {
        "headless": not visible,
        "args": ["--disable-blink-features=AutomationControlled"],
    }
    if exe:
        launch_kwargs["executable_path"] = exe
    browser = p.chromium.launch(**launch_kwargs)
    context = browser.new_context(
        user_agent=(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        )
    )
    return browser, context


# ---------------------------------------------------------------------------
# 1. Web & Academic Search
# ---------------------------------------------------------------------------
class WebSearchArgs(BaseModel):
    query: str = Field(description="Search query (e.g., 'solid state batteries 2025 review').")
    source: Literal["web", "arxiv", "scholar"] = Field(
        default="web",
        description="Search source: 'arxiv' for academic papers with PDFs, 'scholar' for Google Scholar, 'web' for general web.",
    )
    max_results: int = Field(default=5, ge=1, le=10)


@REGISTRY.register(
    name="web_search",
    description="Search the web, arXiv (returns direct PDF URLs), or Google Scholar for articles and research papers.",
    category="browser",
    args_schema=WebSearchArgs,
)
def web_search(args: WebSearchArgs) -> ToolResult:
    if args.source == "arxiv":
        q = urllib.parse.quote(args.query)
        url = (
            f"https://export.arxiv.org/api/query?search_query=all:{q}"
            f"&start=0&max_results={args.max_results}&sortBy=submittedDate&sortOrder=descending"
        )
        resp = httpx.get(url, timeout=20, follow_redirects=True)
        resp.raise_for_status()
        root = ET.fromstring(resp.text)
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        results = []
        for entry in root.findall("atom:entry", ns):
            title = (entry.findtext("atom:title", default="", namespaces=ns) or "").strip()
            title = re.sub(r"\s+", " ", title)
            summary = (entry.findtext("atom:summary", default="", namespaces=ns) or "").strip()
            summary = re.sub(r"\s+", " ", summary)[:400]
            published = (entry.findtext("atom:published", default="", namespaces=ns) or "")[:10]
            abs_url = (entry.findtext("atom:id", default="", namespaces=ns) or "").strip()
            pdf_url = ""
            for link in entry.findall("atom:link", ns):
                if link.attrib.get("title") == "pdf" or link.attrib.get("type") == "application/pdf":
                    pdf_url = link.attrib.get("href", "")
            if not pdf_url and "/abs/" in abs_url:
                pdf_url = abs_url.replace("/abs/", "/pdf/") + ".pdf"
            results.append(
                {
                    "title": title,
                    "published": published,
                    "url": abs_url,
                    "pdf_url": pdf_url,
                    "abstract_snippet": summary,
                }
            )
        return ToolResult(
            ok=True,
            summary=f"Found {len(results)} arXiv papers for '{args.query}'.",
            data={"source": "arxiv", "results": results},
        )

    # General web or Google Scholar via Playwright
    search_url = (
        f"https://scholar.google.com/scholar?q={urllib.parse.quote(args.query)}"
        if args.source == "scholar"
        else f"https://html.duckduckgo.com/html/?q={urllib.parse.quote(args.query)}"
    )
    results = []
    with sync_playwright() as p:
        browser, context = _launch_browser_context(p, visible=False)
        try:
            page = context.new_page()
            page.goto(search_url, timeout=25000, wait_until="domcontentloaded")
            html = page.content()
        finally:
            browser.close()

    soup = BeautifulSoup(html, "html.parser")
    if args.source == "scholar":
        for item in soup.select(".gs_ri")[: args.max_results]:
            a = item.select_one("h3.gs_rt a")
            snip = item.select_one(".gs_rs")
            results.append(
                {
                    "title": a.get_text(strip=True) if a else "",
                    "url": a["href"] if a and a.has_attr("href") else "",
                    "snippet": snip.get_text(" ", strip=True) if snip else "",
                }
            )
    else:
        for item in soup.select(".result")[: args.max_results]:
            a = item.select_one("a.result__a")
            snip = item.select_one(".result__snippet")
            if a:
                results.append(
                    {
                        "title": a.get_text(strip=True),
                        "url": a.get("href", ""),
                        "snippet": snip.get_text(" ", strip=True) if snip else "",
                    }
                )

    return ToolResult(
        ok=True,
        summary=f"Found {len(results)} {args.source} results for '{args.query}'.",
        data={"source": args.source, "results": results},
    )


# ---------------------------------------------------------------------------
# 2. Open & Extract Webpage
# ---------------------------------------------------------------------------
class OpenWebpageArgs(BaseModel):
    url: str = Field(description="Full http/https URL to open.")
    visible: bool = Field(
        default=False,
        description="Set True to open visible Chrome window while extracting.",
    )
    max_chars: int = Field(default=8000, ge=500, le=20000)


@REGISTRY.register(
    name="open_and_extract_webpage",
    description="Open a URL in Chrome/Playwright and extract clean readable text and PDF links.",
    category="browser",
    args_schema=OpenWebpageArgs,
)
def open_and_extract_webpage(args: OpenWebpageArgs) -> ToolResult:
    with sync_playwright() as p:
        browser, context = _launch_browser_context(p, visible=args.visible)
        try:
            page = context.new_page()
            page.goto(args.url, timeout=30000, wait_until="domcontentloaded")
            page.wait_for_timeout(1200)
            title = page.title()
            html = page.content()
        finally:
            browser.close()

    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header", "noscript", "aside"]):
        tag.decompose()
    text = re.sub(r"\n{3,}", "\n\n", soup.get_text("\n", strip=True))
    pdf_links = []
    for a in soup.find_all("a", href=True):
        href = urllib.parse.urljoin(args.url, a["href"])
        if ".pdf" in href.lower() or "/pdf/" in href.lower():
            pdf_links.append(href)

    return ToolResult(
        ok=True,
        summary=f"Extracted {min(len(text), args.max_chars)} chars from '{title}'.",
        data={
            "url": args.url,
            "title": title,
            "pdf_links": list(dict.fromkeys(pdf_links))[:10],
            "text": text[: args.max_chars],
        },
    )


# ---------------------------------------------------------------------------
# 3. Download PDF
# ---------------------------------------------------------------------------
class DownloadPdfArgs(BaseModel):
    url: str = Field(description="Direct URL to the PDF file (e.g., https://arxiv.org/pdf/2401.12345.pdf).")
    filename: Optional[str] = Field(
        default=None, description="Optional filename (saved in Downloads/AgentResearch)."
    )


@REGISTRY.register(
    name="download_pdf",
    description="Download a PDF from a URL into Downloads/AgentResearch, verify it, and return its local path and preview.",
    category="browser",
    args_schema=DownloadPdfArgs,
)
def download_pdf(args: DownloadPdfArgs) -> ToolResult:
    CONFIG.ensure_dirs()
    ts = time.strftime("%Y%m%d_%H%M%S")
    raw_name = args.filename or Path(urllib.parse.urlparse(args.url).path).name or f"paper_{ts}.pdf"
    if not raw_name.lower().endswith(".pdf"):
        raw_name += ".pdf"
    safe_name = re.sub(r"[^a-zA-Z0-9._-]+", "_", raw_name)
    out_path = CONFIG.research_dir / safe_name

    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0"}
    with httpx.Client(timeout=45, follow_redirects=True, headers=headers) as client:
        resp = client.get(args.url)
        resp.raise_for_status()
        out_path.write_bytes(resp.content)

    # Verify valid PDF with PyMuPDF
    try:
        doc = pymupdf.open(out_path)
        pages = len(doc)
        first_page = doc[0].get_text("text")[:1500] if pages > 0 else ""
        doc.close()
    except Exception as exc:
        out_path.unlink(missing_ok=True)
        return ToolResult(
            ok=False,
            summary=f"Downloaded file from {args.url} is not a valid PDF.",
            error=str(exc),
        )

    return ToolResult(
        ok=True,
        summary=f"Downloaded PDF ({pages} pages) to {out_path}",
        data={
            "path": str(out_path),
            "pages": pages,
            "size_kb": round(out_path.stat().st_size / 1024, 1),
            "first_page_preview": first_page,
        },
    )


# ---------------------------------------------------------------------------
# 4. Context-Safe PDF Section Analyzer
# ---------------------------------------------------------------------------
class AnalyzePdfArgs(BaseModel):
    pdf_path: str = Field(description="Local path to the downloaded PDF.")
    max_chars: int = Field(default=10000, ge=2000, le=18000)


@REGISTRY.register(
    name="analyze_pdf_sections",
    description="Extract structured key sections (Abstract, Intro, Methods, Results, Conclusion) from a PDF safely within context limits.",
    category="browser",
    args_schema=AnalyzePdfArgs,
)
def analyze_pdf_sections(args: AnalyzePdfArgs) -> ToolResult:
    p = Path(args.pdf_path)
    if not p.exists():
        return ToolResult(ok=False, summary=f"PDF not found: {p}")

    doc = pymupdf.open(p)
    total_pages = len(doc)
    # Sample beginning, middle, and conclusion pages to stay within local LLM context window
    indices = sorted(
        set(
            list(range(0, min(3, total_pages)))
            + ([total_pages // 2] if total_pages > 4 else [])
            + list(range(max(0, total_pages - 2), total_pages))
        )
    )
    sections = []
    for i in indices:
        sections.append(f"=== Page {i + 1}/{total_pages} ===\n{doc[i].get_text('text')}")
    doc.close()

    combined = "\n".join(sections)[: args.max_chars]
    return ToolResult(
        ok=True,
        summary=f"Extracted key sections ({len(indices)}/{total_pages} pages) from {p.name}.",
        data={"path": str(p), "total_pages": total_pages, "extracted_text": combined},
    )


# ---------------------------------------------------------------------------
# 5. Visible Browser Open, Search & YouTube Play (Leaves Browser Open)
# ---------------------------------------------------------------------------
BROWSER_EXES = {
    "brave": r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
    "chrome": r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "edge": r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
}


class BrowserOpenSearchArgs(BaseModel):
    query_or_url: str = Field(
        description="Search query (e.g., 'skydive' or 'chatgpt skydive') or full URL (e.g., 'https://youtube.com')."
    )
    browser: Literal["brave", "chrome", "edge"] = Field(
        default="brave",
        description="Browser to open maximized on screen ('brave', 'chrome', or 'edge').",
    )
    site: Literal["google", "youtube", "duckduckgo", "direct_url"] = Field(
        default="google",
        description="Where to search: 'google', 'youtube', 'duckduckgo', or 'direct_url' if query_or_url is a URL.",
    )
    play_first_video: bool = Field(
        default=False,
        description="If site is 'youtube', automatically click and play the top video result.",
    )


@REGISTRY.register(
    name="browser_open_and_search",
    description="Open Brave, Chrome, or Edge maximized on screen, navigate to a URL or search Google/YouTube, optionally play the first YouTube video, and leave the browser open.",
    category="browser",
    args_schema=BrowserOpenSearchArgs,
)
def browser_open_and_search(args: BrowserOpenSearchArgs) -> ToolResult:
    import socket
    import subprocess

    exe = BROWSER_EXES.get(args.browser)
    if not exe or not Path(exe).exists():
        exe = CONFIG.chrome_executable

    q = args.query_or_url.strip()
    if args.site == "direct_url" or q.startswith(("http://", "https://")):
        target_url = q if q.startswith(("http://", "https://")) else f"https://{q}"
    elif args.site == "youtube":
        target_url = f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(q)}"
    elif args.site == "duckduckgo":
        target_url = f"https://duckduckgo.com/?q={urllib.parse.quote_plus(q)}"
    else:
        target_url = f"https://www.google.com/search?q={urllib.parse.quote_plus(q)}"

    # Pick a free local CDP port
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        cdp_port = s.getsockname()[1]

    profile_dir = CONFIG.chrome_profile_dir.parent / f"visible_{args.browser}"
    profile_dir.mkdir(parents=True, exist_ok=True)

    subprocess.Popen(
        [
            exe,
            f"--remote-debugging-port={cdp_port}",
            f"--user-data-dir={profile_dir}",
            "--start-maximized",
            "--no-first-run",
            "--no-default-browser-check",
            target_url,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    final_url = target_url
    page_title = ""
    played_video = ""

    # Attach via CDP to verify load and optionally click the first YouTube video,
    # then disconnect without closing the browser window.
    time.sleep(2.0)
    with sync_playwright() as p:
        browser = None
        for _ in range(10):
            try:
                browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{cdp_port}")
                break
            except Exception:
                time.sleep(0.5)
        if browser and browser.contexts:
            ctx = browser.contexts[0]
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            try:
                page.wait_for_load_state("domcontentloaded", timeout=15000)
                if args.site == "youtube" and args.play_first_video:
                    vid = page.locator("ytd-video-renderer a#video-title").first
                    vid.wait_for(state="visible", timeout=15000)
                    played_video = (vid.get_attribute("title") or vid.inner_text() or "").strip()
                    vid.click()
                    page.wait_for_url("**/watch?v=**", timeout=15000)
                final_url = page.url
                page_title = page.title()
            except Exception:
                final_url = page.url
                page_title = page.title()
            finally:
                # Disconnect CDP client; spawned browser process remains open on screen
                browser.close()

    msg = f"Opened {args.browser.title()} maximized at {final_url}"
    if played_video:
        msg += f" and started playing '{played_video}'"
    return ToolResult(
        ok=True,
        summary=msg + ".",
        data={
            "browser": args.browser,
            "url": final_url,
            "title": page_title,
            "played_video": played_video or None,
        },
    )
