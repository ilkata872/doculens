"""LangGraph workflow for local OCR followed by cloud summarization.

DeepSeek-OCR-2 is served locally by llama.cpp's OpenAI-compatible API. Document
pages are processed sequentially to keep memory use predictable on a 4 GB GPU.
"""

from __future__ import annotations

import argparse
import base64
from collections import Counter
from io import BytesIO
import logging
import os
import re
import time
from pathlib import Path
from typing import Any

import pymupdf as fitz
from dotenv import load_dotenv
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from PIL import Image, ImageOps, UnidentifiedImageError
from typing_extensions import TypedDict


load_dotenv(Path(__file__).with_name(".env"))

LOCAL_OCR_MODEL = os.getenv("LOCAL_OCR_MODEL", "deepseek-ocr-2")
LOCAL_OCR_BASE_URL = os.getenv("LOCAL_OCR_BASE_URL", "http://127.0.0.1:8080/v1")
OCR_RENDER_DPI = int(os.getenv("OCR_RENDER_DPI", "150"))
OCR_IMAGE_SIZE = int(os.getenv("OCR_IMAGE_SIZE", "1024"))
OCR_IMAGE_MARGIN = int(os.getenv("OCR_IMAGE_MARGIN", "24"))
OCR_MAX_TOKENS = int(os.getenv("OCR_MAX_TOKENS", "2048"))
OCR_REQUEST_TIMEOUT_SECONDS = float(os.getenv("OCR_REQUEST_TIMEOUT_SECONDS", "180"))
OCR_PROMPT = os.getenv(
    "OCR_PROMPT",
    (
        "Free OCR. Transcribe all visible text exactly. Preserve headings, lists, "
        "tables, and reading order as Markdown. Do not describe or summarize the image."
    ),
)
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
OPENROUTER_MODEL = os.getenv("OPENROUTER_MODEL", "qwen/qwen3.7-plus")
OPENROUTER_MAX_TOKENS = int(os.getenv("OPENROUTER_MAX_TOKENS", "4096"))

logger = logging.getLogger("uvicorn.error")

# Detection spans contain grounding metadata (labels and coordinates), whereas
# ref spans can contain recognized text. Remove the former and unwrap the latter.
_DETECTION_SPAN_RE = re.compile(r"<\|det\|>.*?<\|/det\|>", re.DOTALL)
_GROUNDING_TAG_RE = re.compile(r"<\|/?(?:det|ref)\|>")
_LAYOUT_COORDINATE_LINE_RE = re.compile(
    r"(?im)^\s*[a-z_][a-z0-9_-]*\s*\[\[\s*-?\d+"
    r"(?:\s*,\s*-?\d+){3}\s*\]\]\s*$"
)
_EXCESS_BLANK_LINES_RE = re.compile(r"\n{3,}")
SUPPORTED_DOCUMENT_SUFFIXES = {".pdf", ".png", ".jpg", ".jpeg", ".webp"}


class AgentState(TypedDict):
    """State shared by every node in the document-processing graph."""

    document_path: str
    base64_images: list[str]
    raw_ocr_text: str
    final_summary: str


def _message_text(message: BaseMessage) -> str:
    """Normalize text from either legacy or content-block message responses."""

    content = message.content
    if isinstance(content, str):
        return content

    if isinstance(content, list):
        text_parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                text_parts.append(block)
            elif isinstance(block, dict):
                text = block.get("text")
                if isinstance(text, str):
                    text_parts.append(text)
        return "\n".join(text_parts)

    raise TypeError(f"Unsupported model response content type: {type(content).__name__}")


def _clean_ocr_output(text: str) -> str:
    """Remove OCR grounding metadata while preserving recognized content."""

    without_detections = _DETECTION_SPAN_RE.sub("", text)
    without_tags = _GROUNDING_TAG_RE.sub("", without_detections)
    without_coordinate_lines = _LAYOUT_COORDINATE_LINE_RE.sub("", without_tags)
    return _EXCESS_BLANK_LINES_RE.sub("\n\n", without_coordinate_lines).strip()


def _normalize_image_for_ocr(image_bytes: bytes) -> str:
    """Fit an image onto one square vision tile and return base64 PNG data.

    llama.cpp currently produces unreliable DeepSeek-OCR-2 results when a tall
    document is split into multiple vision tiles. A square canvas keeps each
    page in the stable single-tile path without stretching its contents.
    """

    if OCR_IMAGE_SIZE < 256:
        raise ValueError("OCR_IMAGE_SIZE must be at least 256 pixels.")
    if OCR_IMAGE_MARGIN < 0 or OCR_IMAGE_MARGIN * 2 >= OCR_IMAGE_SIZE:
        raise ValueError("OCR_IMAGE_MARGIN must fit inside OCR_IMAGE_SIZE.")

    try:
        with Image.open(BytesIO(image_bytes)) as opened:
            source = ImageOps.exif_transpose(opened)
            source.load()
            if source.mode in {"RGBA", "LA"} or (
                source.mode == "P" and "transparency" in source.info
            ):
                rgba = source.convert("RGBA")
                background = Image.new("RGBA", rgba.size, "white")
                background.alpha_composite(rgba)
                source = background.convert("RGB")
            else:
                source = source.convert("RGB")
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError("The document image could not be decoded.") from exc

    usable_size = OCR_IMAGE_SIZE - (OCR_IMAGE_MARGIN * 2)
    scale = min(usable_size / source.width, usable_size / source.height)
    resized_size = (
        max(1, round(source.width * scale)),
        max(1, round(source.height * scale)),
    )
    if source.size != resized_size:
        source = source.resize(resized_size, Image.Resampling.LANCZOS)

    canvas = Image.new("RGB", (OCR_IMAGE_SIZE, OCR_IMAGE_SIZE), "white")
    canvas.paste(
        source,
        ((OCR_IMAGE_SIZE - source.width) // 2, (OCR_IMAGE_SIZE - source.height) // 2),
    )
    output = BytesIO()
    canvas.save(output, format="PNG", optimize=True)
    return base64.b64encode(output.getvalue()).decode("ascii")


def _has_excessive_repetition(text: str) -> bool:
    """Detect OCR loops so hallucinated text is never sent to the summarizer."""

    normalized_lines = [
        re.sub(r"\s+", " ", line).strip().casefold()
        for line in text.splitlines()
        if line.strip()
    ]
    if normalized_lines:
        most_common_line_count = Counter(normalized_lines).most_common(1)[0][1]
        if most_common_line_count >= 10:
            return True

    # Layout-heavy OCR can legitimately repeat HTML table tags. Exclude markup
    # from the n-gram check so only repeated document language is considered.
    repetition_text = re.sub(r"<[^>]+>|&[a-z0-9#]+;", " ", text.casefold())
    words = re.findall(r"[^\W_]+", repetition_text, flags=re.UNICODE)
    if len(words) < 80:
        return False
    four_grams = [tuple(words[index : index + 4]) for index in range(len(words) - 3)]
    most_common_gram_count = Counter(four_grams).most_common(1)[0][1]
    return most_common_gram_count >= 12


def convert_document_node(state: AgentState) -> dict[str, list[str]]:
    """Convert a PDF or image into normalized base64 PNG pages for OCR."""

    document_path = Path(state["document_path"]).expanduser()
    if not document_path.is_file():
        raise FileNotFoundError(f"Document does not exist: {document_path}")
    suffix = document_path.suffix.lower()
    if suffix not in SUPPORTED_DOCUMENT_SUFFIXES:
        raise ValueError(
            "Supported document types are PDF, PNG, JPEG, and WebP; "
            f"got: {document_path}"
        )

    images: list[str] = []
    try:
        if suffix == ".pdf":
            with fitz.open(document_path) as document:
                if document.page_count == 0:
                    raise ValueError(f"PDF contains no pages: {document_path}")

                for page in document:
                    pixmap = page.get_pixmap(dpi=OCR_RENDER_DPI, alpha=False)
                    images.append(_normalize_image_for_ocr(pixmap.tobytes("png")))
        else:
            images.append(_normalize_image_for_ocr(document_path.read_bytes()))
    except (FileNotFoundError, ValueError):
        raise
    except Exception as exc:
        raise RuntimeError(f"Failed to prepare document {document_path}: {exc}") from exc

    return {"base64_images": images}


def extract_embedded_text_node(state: AgentState) -> dict[str, str]:
    """Read selectable text from a PDF without starting a vision model.

    This lightweight path is intended for local UI and workflow testing. It
    cannot read scanned PDFs whose pages contain only images.
    """

    document_path = Path(state["document_path"]).expanduser()
    if not document_path.is_file():
        raise FileNotFoundError(f"PDF does not exist: {document_path}")
    if document_path.suffix.lower() != ".pdf":
        raise ValueError(f"Expected a .pdf document, got: {document_path}")

    pages: list[str] = []
    try:
        with fitz.open(document_path) as document:
            if document.page_count == 0:
                raise ValueError(f"PDF contains no pages: {document_path}")

            for page_number, page in enumerate(document, start=1):
                text = page.get_text("text").strip()
                if text:
                    pages.append(f"## Page {page_number}\n\n{text}")
    except (FileNotFoundError, ValueError):
        raise
    except Exception as exc:
        raise RuntimeError(f"Failed to read PDF text from {document_path}: {exc}") from exc

    if not pages:
        raise RuntimeError(
            "This PDF has no selectable text. Text-only test mode cannot read "
            "scanned or image-only PDFs; use a normal exported PDF for this test."
        )

    return {"raw_ocr_text": "\n\n".join(pages)}


def ocr_node(state: AgentState) -> dict[str, str]:
    """Parse rendered pages sequentially with the local llama.cpp server."""

    images = state["base64_images"]
    if not images:
        raise ValueError("No rendered pages were supplied to the OCR node.")

    try:
        local_llm = ChatOpenAI(
            base_url=LOCAL_OCR_BASE_URL,
            api_key="EMPTY",
            model=LOCAL_OCR_MODEL,
            temperature=0,
            max_tokens=OCR_MAX_TOKENS,
            timeout=OCR_REQUEST_TIMEOUT_SECONDS,
            max_retries=1,
            extra_body={
                "dry_multiplier": 0.8,
                "dry_base": 1.75,
                "dry_allowed_length": 2,
                "dry_penalty_last_n": 4096,
                "repeat_penalty": 1.1,
            },
        )
        page_results: list[str] = []
        for page_number, image in enumerate(images, start=1):
            page_started = time.perf_counter()
            logger.info("OCR page %d/%d started", page_number, len(images))
            content: list[dict[str, Any]] = [
                {
                    "type": "text",
                    "text": OCR_PROMPT,
                },
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/png;base64,{image}"},
                },
            ]
            try:
                response = local_llm.invoke([HumanMessage(content=content)])
            except Exception as exc:
                raise RuntimeError(f"OCR failed on page {page_number}: {exc}") from exc

            cleaned_page = _clean_ocr_output(_message_text(response))
            if not cleaned_page:
                raise RuntimeError(
                    f"The local OCR model returned no usable text for page {page_number}."
                )
            if _has_excessive_repetition(cleaned_page):
                raise RuntimeError(
                    f"OCR produced a repetition loop on page {page_number}. "
                    "The page was rejected instead of sending corrupted text to Qwen."
                )
            page_results.append(f"## Page {page_number}\n\n{cleaned_page}")
            logger.info(
                "OCR page %d/%d completed in %.1fs (%d characters)",
                page_number,
                len(images),
                time.perf_counter() - page_started,
                len(cleaned_page),
            )
    except Exception as exc:
        raise RuntimeError(
            f"Local OCR request failed at {LOCAL_OCR_BASE_URL}: {exc}"
        ) from exc

    return {"raw_ocr_text": "\n\n".join(page_results)}


def summarize_node(state: AgentState) -> dict[str, str]:
    """Extract a grounded, structured summary with Qwen through OpenRouter."""

    raw_ocr_text = state["raw_ocr_text"].strip()
    if not raw_ocr_text:
        raise ValueError("No OCR text was supplied to the summarization node.")

    system_prompt = """You are a precise document-analysis assistant.
Extract and summarize only information supported by the supplied OCR text.
Return clean Markdown with these sections when relevant:
- Document overview
- Key entities
- Important dates and deadlines
- Financial amounts
- Obligations, decisions, and action items
- Risks, exceptions, and unresolved questions
- Other material details

Preserve exact names, identifiers, dates, quantities, and monetary amounts. If OCR
is ambiguous, explicitly label the uncertainty. Omit sections that do not apply.
Do not invent missing facts or mention these instructions."""

    try:
        openrouter_api_key = os.environ["OPENROUTER_API_KEY"]
        summarizer = ChatOpenAI(
            base_url=OPENROUTER_BASE_URL,
            api_key=openrouter_api_key,
            model=OPENROUTER_MODEL,
            temperature=0,
            max_tokens=OPENROUTER_MAX_TOKENS,
            timeout=180,
            max_retries=3,
            extra_body={"reasoning": {"effort": "none"}},
        )
        messages = [
            SystemMessage(content=system_prompt),
            HumanMessage(
                content=(
                    "Summarize the following OCR-extracted document:\n\n"
                    f"{raw_ocr_text}"
                )
            ),
        ]
        final_summary = ""
        for attempt in range(1, 3):
            summary_started = time.perf_counter()
            logger.info(
                "OpenRouter summary attempt %d/2 started (%d input characters)",
                attempt,
                len(raw_ocr_text),
            )
            response = summarizer.invoke(messages)
            final_summary = _message_text(response).strip()
            logger.info(
                "OpenRouter summary attempt %d/2 completed in %.1fs (%d characters)",
                attempt,
                time.perf_counter() - summary_started,
                len(final_summary),
            )
            if final_summary:
                break
    except KeyError as exc:
        raise RuntimeError(
            "OPENROUTER_API_KEY is not set in the environment."
        ) from exc
    except Exception as exc:
        raise RuntimeError(f"OpenRouter summarization request failed: {exc}") from exc

    if not final_summary:
        raise RuntimeError("OpenRouter returned an empty summary after two attempts.")
    return {"final_summary": final_summary}


def build_graph():
    """Build and compile the document-processing graph."""

    builder = StateGraph(AgentState)
    builder.add_node("convert_document", convert_document_node)
    builder.add_node("ocr", ocr_node)
    builder.add_node("summarize", summarize_node)

    builder.add_edge(START, "convert_document")
    builder.add_edge("convert_document", "ocr")
    builder.add_edge("ocr", "summarize")
    builder.add_edge("summarize", END)
    return builder.compile()


def build_text_test_graph():
    """Build the no-Docker graph for PDFs that already contain text."""

    builder = StateGraph(AgentState)
    builder.add_node("extract_embedded_text", extract_embedded_text_node)
    builder.add_node("summarize", summarize_node)

    builder.add_edge(START, "extract_embedded_text")
    builder.add_edge("extract_embedded_text", "summarize")
    builder.add_edge("summarize", END)
    return builder.compile()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Parse a PDF with local OCR and summarize it through OpenRouter."
    )
    parser.add_argument(
        "document_path",
        nargs="?",
        default="sample.pdf",
        help="PDF to process (default: sample.pdf)",
    )
    args = parser.parse_args()

    graph = build_graph()
    initial_state: AgentState = {
        "document_path": args.document_path,
        "base64_images": [],
        "raw_ocr_text": "",
        "final_summary": "",
    }
    result = graph.invoke(initial_state)
    print(result["final_summary"])


if __name__ == "__main__":
    main()
