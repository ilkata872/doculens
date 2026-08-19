<p align="center">
  <img src="frontend/public/og.png" alt="DocuLens — From PDF to clarity" width="100%" />
</p>

<h1 align="center">DocuLens</h1>

<p align="center">
  A privacy-first document intelligence application that combines local GPU OCR with cloud reasoning.
</p>

<p align="center">
  <strong>Made by Ilian Penkov at SmartVerse Group.</strong>
</p>

## Overview

DocuLens turns PDFs and document images into clean Markdown and structured summaries. Visual extraction runs locally with DeepSeek-OCR-2 through a CUDA-enabled `llama.cpp` server; only the extracted text is sent to Qwen through OpenRouter for analysis.

The result is a practical hybrid architecture: sensitive source files stay on the user's machine, a 4 GB consumer GPU handles vision inference, and a frontier cloud model handles long-form reasoning.

## Highlights

- Local OCR accelerated by NVIDIA CUDA
- Structured summaries orchestrated with LangGraph
- PDF, PNG, JPEG, and WebP support up to 50 MB
- Scanned documents, handwriting, forms, financial statements, and tables
- Sequential page processing designed for 4 GB VRAM
- Raw OCR and summary views with copy and Markdown download actions
- Dark, responsive React interface
- One-click Windows start and stop launchers
- OCR repetition detection and safe single-tile image normalization

## Architecture

```mermaid
flowchart LR
    A["PDF or image"] --> B["PyMuPDF + Pillow\nlocal preprocessing"]
    B --> C["DeepSeek-OCR-2 Q4_K_M\nllama.cpp + CUDA"]
    C --> D["Clean Markdown\nlocal output"]
    D --> E["LangGraph workflow"]
    E --> F["Qwen via OpenRouter\nstructured reasoning"]
    F --> G["React results UI"]
```

Privacy boundary: the original document and rendered page images remain local. Only OCR-extracted text is sent to OpenRouter.

## Technology stack

| Layer | Technology |
| --- | --- |
| Workflow orchestration | LangGraph |
| Local vision model | DeepSeek-OCR-2 Q4_K_M GGUF |
| Local inference | llama.cpp OpenAI-compatible server |
| GPU acceleration | NVIDIA CUDA |
| Cloud reasoning | Qwen through OpenRouter |
| API | FastAPI + Uvicorn |
| Document processing | PyMuPDF + Pillow |
| Frontend | React 19 + TypeScript + Vinext/Vite |

## Tested configuration

- Windows 11
- NVIDIA GeForce RTX 3050 Laptop GPU with 4 GB VRAM
- 32 GB system RAM
- Python 3.12
- Node.js 22+

On the tested 4 GB GPU, pages are processed one at a time. A 10-page mixed-layout document typically completes local OCR in roughly two minutes, followed by the OpenRouter summary request. Performance varies with page density and network/model-provider latency.

## Quick start on Windows

### 1. Prerequisites

Install:

- [Python 3.12+](https://www.python.org/downloads/)
- [Node.js 22+](https://nodejs.org/)
- A current NVIDIA driver
- An [OpenRouter](https://openrouter.ai/) API key

### 2. Clone the repository

```powershell
git clone https://github.com/ilkata872/doculens

cd ocr-project
```

### 3. Add the local OCR runtime

Download a Windows CUDA build from the official [llama.cpp releases](https://github.com/ggml-org/llama.cpp/releases) page. Extract the Windows CUDA binary archive and its matching CUDA runtime archive into:

```text
runtime/llama/
```

The launcher must be able to find:

```text
runtime/llama/llama-server.exe
```

### 4. Download the OCR model

Create the model directory:

```powershell
New-Item -ItemType Directory -Force .\models\deepseek-ocr-2
```

Download the Q4 model and Q8 vision projector from [DeepSeek-OCR-2-GGUF](https://huggingface.co/sabafallah/DeepSeek-OCR-2-GGUF):

```powershell
curl.exe -L --fail --retry 5 -C - `
  -o ".\models\deepseek-ocr-2\deepseek-ocr-2-Q4_K_M.gguf" `
  "https://huggingface.co/sabafallah/DeepSeek-OCR-2-GGUF/resolve/main/deepseek-ocr-2-Q4_K_M.gguf?download=true"

curl.exe -L --fail --retry 5 -C - `
  -o ".\models\deepseek-ocr-2\mmproj-deepseek-ocr-2-q8_0.gguf" `
  "https://huggingface.co/sabafallah/DeepSeek-OCR-2-GGUF/resolve/main/mmproj-deepseek-ocr-2-q8_0.gguf?download=true"
```

The model and projector require approximately 2.35 GiB. They are intentionally excluded from Git.

### 5. Configure OpenRouter

```powershell
Copy-Item .env.example .env
```

Open `.env` and replace the placeholder key:

```dotenv
OPENROUTER_API_KEY=your-openrouter-key
```

Never commit `.env`; it is excluded by `.gitignore`.

### 6. Start DocuLens

Double-click:

```text
START_DOCULENS.cmd
```

The first launch creates the Python environment, installs frontend dependencies, starts the local OCR server and API, and opens [http://localhost:3000](http://localhost:3000).

When finished, double-click `STOP_DOCULENS.cmd` to release GPU memory and stop all project-owned services.

## Manual development setup

Open PowerShell in the repository root:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

cd .\frontend
npm install
cd ..
```

Run the three services in separate PowerShell windows:

```powershell
.\start_ocr_server.ps1
```

```powershell
.\.venv\Scripts\python.exe server.py
```

```powershell
cd .\frontend
npm run dev
```

## Processing pipeline

1. Validate the uploaded PDF or image.
2. Render PDF pages locally at 150 DPI.
3. Fit every page onto a 1024 × 1024 canvas without stretching.
4. Transcribe pages sequentially with local DeepSeek-OCR-2.
5. Remove grounding metadata and reject obvious repetition loops.
6. Send only the extracted Markdown to OpenRouter.
7. Return both raw OCR and a structured summary to the frontend.

The square normalization step avoids a known multi-tile failure mode that can cause repetitive hallucinations on tall document pages in current llama.cpp DeepSeek-OCR-2 integrations.

## API

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` | `/api/health` | Backend, OCR engine, and OpenRouter configuration status |
| `POST` | `/api/process` | Upload and process a supported document |

The FastAPI server listens on `http://127.0.0.1:8001` by default.

## Project structure

```text
ocr-project/
├── agent_graph.py          # LangGraph state, OCR, and summarization nodes
├── server.py               # FastAPI upload and processing API
├── frontend/               # React application
├── start_ocr_server.ps1    # CUDA llama.cpp launcher
├── start_app.ps1           # Full application launcher
├── stop_app.ps1            # Project process cleanup
├── START_DOCULENS.cmd      # One-click Windows start
├── STOP_DOCULENS.cmd       # One-click Windows stop
├── requirements.txt
└── .env.example
```

Local model files, llama.cpp binaries, virtual environments, build output, logs, and API secrets are excluded from version control.

## Limitations

- OpenRouter summarization requires internet access and may incur provider costs.
- OCR quality depends on scan resolution, handwriting clarity, and page complexity.
- The 4 GB configuration processes pages sequentially; parallel inference is intentionally disabled to avoid RAM spillover.
- The supplied launch scripts target Windows and NVIDIA CUDA.

## Author

**Ilian Penkov**  
SmartVerse Group

Built as an applied AI document-intelligence project combining local multimodal inference, graph-based orchestration, cloud reasoning, and production-style web UX.
