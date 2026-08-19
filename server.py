"""Local HTTP API for the DocuLens frontend."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import tempfile
from io import BytesIO
from pathlib import Path
from typing import Literal

import httpx
import pymupdf as fitz
import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel


PROJECT_ROOT = Path(__file__).resolve().parent
load_dotenv(PROJECT_ROOT / ".env")

from agent_graph import (  # noqa: E402
    AgentState,
    LOCAL_OCR_BASE_URL,
    build_graph,
    build_text_test_graph,
)


MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_MB", "50")) * 1024 * 1024
SUPPORTED_UPLOAD_SUFFIXES = {".pdf", ".png", ".jpg", ".jpeg", ".webp"}
TEXT_ONLY_MODE = (
    "--text-only" in sys.argv
    or os.getenv("DOCULENS_TEXT_ONLY", "").strip().lower() in {"1", "true", "yes"}
)
FRONTEND_ORIGINS = [
    origin.strip()
    for origin in os.getenv(
        "FRONTEND_ORIGINS",
        "http://localhost:3000,http://127.0.0.1:3000",
    ).split(",")
    if origin.strip()
]

app = FastAPI(title="DocuLens API", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=FRONTEND_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)

graph = build_text_test_graph() if TEXT_ONLY_MODE else build_graph()
processing_lock = asyncio.Semaphore(1)


class HealthResponse(BaseModel):
    backend: Literal["ready"]
    mode: Literal["ocr", "text-only"]
    ocr_engine: Literal["ready", "offline"]
    openrouter_configured: bool


class ProcessResponse(BaseModel):
    filename: str
    page_count: int
    raw_ocr_text: str
    final_summary: str


@app.get("/api/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    ocr_status: Literal["ready", "offline"] = "offline"
    if not TEXT_ONLY_MODE:
        try:
            async with httpx.AsyncClient(timeout=1.5) as client:
                response = await client.get(f"{LOCAL_OCR_BASE_URL}/models")
                if response.is_success:
                    ocr_status = "ready"
        except httpx.HTTPError:
            pass

    return HealthResponse(
        backend="ready",
        mode="text-only" if TEXT_ONLY_MODE else "ocr",
        ocr_engine=ocr_status,
        openrouter_configured=bool(os.getenv("OPENROUTER_API_KEY")),
    )


@app.post("/api/process", response_model=ProcessResponse)
async def process_document(file: UploadFile = File(...)) -> ProcessResponse:
    filename = file.filename or "document.pdf"
    suffix = Path(filename).suffix.lower()
    if suffix not in SUPPORTED_UPLOAD_SUFFIXES:
        raise HTTPException(
            status_code=415,
            detail="Please upload a PDF, PNG, JPEG, or WebP document.",
        )
    if TEXT_ONLY_MODE and suffix != ".pdf":
        raise HTTPException(
            status_code=415,
            detail="Text-only test mode accepts PDFs with selectable text only.",
        )

    payload = await file.read(MAX_UPLOAD_BYTES + 1)
    await file.close()
    if not payload:
        raise HTTPException(status_code=400, detail="The uploaded document is empty.")
    if len(payload) > MAX_UPLOAD_BYTES:
        limit_mb = MAX_UPLOAD_BYTES // (1024 * 1024)
        raise HTTPException(
            status_code=413,
            detail=f"The document is larger than the {limit_mb} MB upload limit.",
        )
    if suffix == ".pdf":
        if b"%PDF-" not in payload[:1024]:
            raise HTTPException(status_code=415, detail="The file is not a valid PDF.")
    else:
        try:
            with Image.open(BytesIO(payload)) as uploaded_image:
                uploaded_image.verify()
        except (UnidentifiedImageError, OSError) as exc:
            raise HTTPException(
                status_code=415,
                detail="The file is not a valid PNG, JPEG, or WebP image.",
            ) from exc

    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as temp_file:
            temp_file.write(payload)
            temporary_path = Path(temp_file.name)

        initial_state: AgentState = {
            "document_path": str(temporary_path),
            "base64_images": [],
            "raw_ocr_text": "",
            "final_summary": "",
        }
        async with processing_lock:
            result = await asyncio.to_thread(graph.invoke, initial_state)

        if TEXT_ONLY_MODE:
            with fitz.open(temporary_path) as document:
                page_count = document.page_count
        else:
            page_count = len(result["base64_images"])

        return ProcessResponse(
            filename=filename,
            page_count=page_count,
            raw_ocr_text=result["raw_ocr_text"],
            final_summary=result["final_summary"],
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the local DocuLens API.")
    parser.add_argument(
        "--text-only",
        action="store_true",
        help="Skip local vision OCR and read embedded PDF text for testing.",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", default=8001, type=int)
    args = parser.parse_args()

    if args.text_only:
        print("DocuLens text-only test mode: the OCR server is not required.")
        print("Use a PDF with selectable text; scanned PDFs need the OCR mode.")
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
