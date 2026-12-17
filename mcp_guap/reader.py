"""Document text extraction for study materials (PDF, DOCX, PPTX, plain text)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from .auth import LMS_HOST
from .guap_client import GuapError, download_material_async
from .lms_client import lms_download_file_async

DEFAULT_MAX_CHARS = 25_000

TEXT_EXTENSIONS = frozenset({
    ".txt",
    ".md",
    ".markdown",
    ".csv",
    ".tsv",
    ".json",
    ".xml",
    ".yaml",
    ".yml",
    ".py",
    ".js",
    ".ts",
    ".c",
    ".cpp",
    ".h",
    ".hpp",
    ".java",
    ".cs",
    ".sql",
    ".sh",
    ".bat",
    ".ps1",
    ".ini",
    ".cfg",
    ".toml",
    ".log",
    ".tex",
})


class MaterialReadError(GuapError):
    """Raised when a document cannot be parsed or its format is unsupported."""


def _extract_pdf(path: Path) -> tuple[str, dict[str, Any]]:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    parts: list[str] = []
    for idx, page in enumerate(reader.pages, start=1):
        txt = (page.extract_text() or "").strip()
        if txt:
            parts.append(f"--- Page {idx} ---\n{txt}")
    return "\n\n".join(parts), {"pages": len(reader.pages)}


def _extract_docx(path: Path) -> tuple[str, dict[str, Any]]:
    from docx import Document

    doc = Document(str(path))
    parts: list[str] = []

    for p in doc.paragraphs:
        txt = p.text.strip()
        if txt:
            parts.append(txt)

    for tbl in doc.tables:
        rows_txt: list[str] = []
        for row in tbl.rows:
            cells = [c.text.strip().replace("\n", " ") for c in row.cells]
            if any(cells):
                rows_txt.append(" | ".join(cells))
        if rows_txt:
            parts.append("\n".join(rows_txt))

    return "\n\n".join(parts), {
        "paragraphs": len(doc.paragraphs),
        "tables": len(doc.tables),
    }


def _extract_pptx(path: Path) -> tuple[str, dict[str, Any]]:
    from pptx import Presentation

    prs = Presentation(str(path))
    slides_out: list[str] = []

    for idx, slide in enumerate(prs.slides, start=1):
        lines: list[str] = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                for p in shape.text_frame.paragraphs:
                    txt = p.text.strip()
                    if txt:
                        lines.append(txt)
            if shape.has_table:
                for row in shape.table.rows:
                    cells = [c.text.strip().replace("\n", " ") for c in row.cells]
                    if any(cells):
                        lines.append(" | ".join(cells))
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                lines.append(f"[Notes] {notes}")
        if lines:
            slides_out.append(f"--- Slide {idx} ---\n" + "\n".join(lines))

    return "\n\n".join(slides_out), {"slides": len(prs.slides)}


def _extract_html(path: Path) -> tuple[str, dict[str, Any]]:
    raw = path.read_text(encoding="utf-8", errors="replace")
    soup = BeautifulSoup(raw, "lxml")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    lines = [line.strip() for line in soup.get_text("\n").split("\n") if line.strip()]
    return "\n".join(lines), {}


def extract_text_from_file(
    file_path: str | Path,
    *,
    max_chars: int = DEFAULT_MAX_CHARS,
) -> dict[str, Any]:
    """Extract readable text from a local PDF, DOCX, PPTX, HTML, or plain-text file."""
    path = Path(file_path).expanduser()
    if not path.exists():
        raise FileNotFoundError(f"File not found: {file_path}")
    if not path.is_file():
        raise ValueError(f"Path is not a file: {file_path}")

    ext = path.suffix.lower()
    meta: dict[str, Any] = {}

    if ext == ".pdf":
        text, meta = _extract_pdf(path)
    elif ext == ".docx":
        text, meta = _extract_docx(path)
    elif ext == ".pptx":
        text, meta = _extract_pptx(path)
    elif ext in (".html", ".htm"):
        text, meta = _extract_html(path)
    elif ext in TEXT_EXTENSIONS:
        text = path.read_text(encoding="utf-8", errors="replace")
    else:
        raise MaterialReadError(
            f"Unsupported file format {ext!r} for text extraction. "
            "Supported: .pdf, .docx, .pptx, .html, .txt, .md, .csv, .json, and source code files."
        )

    total_chars = len(text)
    truncated = max_chars > 0 and total_chars > max_chars
    out_text = text[:max_chars] if truncated else text

    return {
        "path": str(path),
        "filename": path.name,
        "format": ext.lstrip(".") or "unknown",
        "size": path.stat().st_size,
        "total_chars": total_chars,
        "truncated": truncated,
        "metadata": meta,
        "text": out_text,
    }


def _is_url(source: str) -> bool:
    s = source.strip()
    if s.startswith("/"):
        return True
    parsed = urlparse(s)
    return parsed.scheme in ("http", "https") and bool(parsed.hostname)


async def read_material_async(
    source: str,
    cookie: str | None = None,
    *,
    max_chars: int = DEFAULT_MAX_CHARS,
    save_dir: str | None = None,
) -> dict[str, Any]:
    """Read text from a local file path or download a remote material URL and extract its text."""
    source_str = source.strip()
    download_info: dict[str, Any] | None = None

    if _is_url(source_str):
        parsed = urlparse(source_str)
        if parsed.scheme == "https" and (parsed.hostname or "").lower() == LMS_HOST:
            download_info = await lms_download_file_async(source_str, save_dir=save_dir, cookie_string=cookie)
        else:
            if not cookie:
                raise ValueError("Cookie is required to download remote material URLs.")
            download_info = await download_material_async(cookie, source_str, save_dir=save_dir)
        local_path = Path(download_info["path"])
    else:
        local_path = Path(source_str).expanduser()

    extracted = await asyncio.to_thread(extract_text_from_file, local_path, max_chars=max_chars)
    if download_info is not None:
        extracted["source_url"] = source_str
        extracted["download_source"] = download_info.get("source")
        extracted["content_type"] = download_info.get("content_type")
    return extracted


def read_material(
    source: str,
    cookie: str | None = None,
    *,
    max_chars: int = DEFAULT_MAX_CHARS,
    save_dir: str | None = None,
) -> dict[str, Any]:
    return asyncio.run(
        read_material_async(source, cookie=cookie, max_chars=max_chars, save_dir=save_dir)
    )
