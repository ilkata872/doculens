"use client";

import { DragEvent, KeyboardEvent, useEffect, useRef, useState } from "react";

const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8001";
const MAX_FILE_BYTES = 50 * 1024 * 1024;
const SUPPORTED_EXTENSIONS = [".pdf", ".png", ".jpg", ".jpeg", ".webp"];

type Health = {
  backend: "ready";
  mode: "ocr" | "text-only";
  ocr_engine: "ready" | "offline";
  openrouter_configured: boolean;
};

type ProcessResult = {
  filename: string;
  page_count: number;
  raw_ocr_text: string;
  final_summary: string;
};

type AppStatus = "idle" | "processing" | "complete" | "error";
type ResultTab = "summary" | "ocr";

const PROCESSING_STAGES = [
  "Preparing document pages",
  "Processing pages locally — this can take several minutes",
  "Still working — OCR and summarization run sequentially",
];

const TEXT_PROCESSING_STAGES = [
  "Reading selectable PDF text",
  "Preparing document content",
  "Creating the structured summary",
];

function formatBytes(bytes: number) {
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function InlineText({ text }: { text: string }) {
  const parts = text.split(/(\*\*[^*]+\*\*)/g);
  return parts.map((part, index) =>
    part.startsWith("**") && part.endsWith("**") ? (
      <strong key={index}>{part.slice(2, -2)}</strong>
    ) : (
      <span key={index}>{part}</span>
    ),
  );
}

function MarkdownView({ content }: { content: string }) {
  return (
    <div className="markdown-view">
      {content.split("\n").map((line, index) => {
        const heading = line.match(/^(#{1,3})\s+(.+)$/);
        if (heading) {
          const Tag = `h${Math.min(heading[1].length + 1, 4)}` as "h2" | "h3" | "h4";
          return (
            <Tag key={index}>
              <InlineText text={heading[2]} />
            </Tag>
          );
        }
        if (/^[-*]\s+/.test(line)) {
          return (
            <div className="markdown-list-item" key={index}>
              <span aria-hidden="true" />
              <p><InlineText text={line.replace(/^[-*]\s+/, "")} /></p>
            </div>
          );
        }
        if (/^\d+\.\s+/.test(line)) {
          return (
            <div className="markdown-list-item numbered" key={index}>
              <span>{line.match(/^\d+/)?.[0]}</span>
              <p><InlineText text={line.replace(/^\d+\.\s+/, "")} /></p>
            </div>
          );
        }
        return line ? <p key={index}><InlineText text={line} /></p> : <div className="line-break" key={index} />;
      })}
    </div>
  );
}

export default function Home() {
  const inputRef = useRef<HTMLInputElement>(null);
  const abortRef = useRef<AbortController | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [dragging, setDragging] = useState(false);
  const [health, setHealth] = useState<Health | null>(null);
  const [status, setStatus] = useState<AppStatus>("idle");
  const [stage, setStage] = useState(0);
  const [error, setError] = useState("");
  const [result, setResult] = useState<ProcessResult | null>(null);
  const [tab, setTab] = useState<ResultTab>("summary");
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    let active = true;
    const checkHealth = async () => {
      try {
        const response = await fetch(`${API_URL}/api/health`);
        if (response.ok && active) setHealth(await response.json());
      } catch {
        if (active) setHealth(null);
      }
    };
    void checkHealth();
    const timer = window.setInterval(checkHealth, 10000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, []);

  useEffect(() => {
    if (status !== "processing") return;
    const first = window.setTimeout(() => setStage(1), 3500);
    const second = window.setTimeout(() => setStage(2), 15000);
    return () => {
      window.clearTimeout(first);
      window.clearTimeout(second);
    };
  }, [status]);

  const chooseFile = (candidate?: File) => {
    setError("");
    setResult(null);
    setStatus("idle");
    if (!candidate) return;
    const lowercaseName = candidate.name.toLowerCase();
    if (!SUPPORTED_EXTENSIONS.some((extension) => lowercaseName.endsWith(extension))) {
      setError("Choose a PDF, PNG, JPEG, or WebP document to continue.");
      setStatus("error");
      return;
    }
    if (candidate.size > MAX_FILE_BYTES) {
      setError("This document is larger than the 50 MB limit.");
      setStatus("error");
      return;
    }
    setFile(candidate);
  };

  const onDrop = (event: DragEvent<HTMLDivElement>) => {
    event.preventDefault();
    setDragging(false);
    chooseFile(event.dataTransfer.files[0]);
  };

  const onDropzoneKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      inputRef.current?.click();
    }
  };

  const processFile = async () => {
    if (!file) return;
    const controller = new AbortController();
    abortRef.current = controller;
    setStage(0);
    setStatus("processing");
    setError("");
    setResult(null);

    const formData = new FormData();
    formData.append("file", file);
    try {
      const response = await fetch(`${API_URL}/api/process`, {
        method: "POST",
        body: formData,
        signal: controller.signal,
      });
      const body = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(body.detail ?? "The document could not be processed.");
      setResult(body);
      setTab("summary");
      setStatus("complete");
    } catch (requestError) {
      if (requestError instanceof DOMException && requestError.name === "AbortError") {
        setStatus("idle");
        return;
      }
      setError(requestError instanceof Error ? requestError.message : "Unexpected processing error.");
      setStatus("error");
    } finally {
      abortRef.current = null;
    }
  };

  const reset = () => {
    abortRef.current?.abort();
    setFile(null);
    setResult(null);
    setStatus("idle");
    setError("");
    if (inputRef.current) inputRef.current.value = "";
  };

  const currentContent = tab === "summary" ? result?.final_summary : result?.raw_ocr_text;
  const processingStages = health?.mode === "text-only" ? TEXT_PROCESSING_STAGES : PROCESSING_STAGES;

  const copyResult = async () => {
    if (!currentContent) return;
    await navigator.clipboard.writeText(currentContent);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1800);
  };

  const downloadResult = () => {
    if (!currentContent || !result) return;
    const blob = new Blob([currentContent], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = `${result.filename.replace(/\.(pdf|png|jpe?g|webp)$/i, "")}-${tab}.md`;
    anchor.click();
    URL.revokeObjectURL(url);
  };

  return (
    <main className="app-shell">
      <div className="ambient ambient-one" />
      <div className="ambient ambient-two" />

      <header className="topbar">
        <a className="brand" href="#top" aria-label="DocuLens home">
          <span className="brand-mark"><span /></span>
          <span>DOCULENS</span>
        </a>
        <div className="system-status" aria-label="System status">
          <span className={`status-chip ${health ? "online" : "offline"}`}>
            <i /> API {health ? "ready" : "offline"}
          </span>
          <span className={`status-chip ${health?.mode === "text-only" || health?.ocr_engine === "ready" ? "online" : "offline"}`}>
            <i /> {health?.mode === "text-only"
              ? "PDF text mode ready"
              : `DeepSeek OCR ${health?.ocr_engine === "ready" ? "ready" : "offline"}`}
          </span>
        </div>
      </header>

      <section className="hero" id="top">
        <div className="eyebrow"><span>01</span> PRIVATE DOCUMENT INTELLIGENCE</div>
        <h1>From document<br />to <em>clarity.</em></h1>
        <p>Extract every page locally, then turn the result into a precise, structured summary.</p>
      </section>

      <section className={`workspace ${result ? "has-result" : ""}`}>
        <div className="upload-panel">
          <div className="panel-label"><span>INPUT</span><span>PDF / IMAGE · MAX 50 MB</span></div>

          {!file ? (
            <div
              className={`dropzone ${dragging ? "dragging" : ""}`}
              role="button"
              tabIndex={0}
              onClick={() => inputRef.current?.click()}
              onKeyDown={onDropzoneKeyDown}
              onDragEnter={(event) => { event.preventDefault(); setDragging(true); }}
              onDragOver={(event) => event.preventDefault()}
              onDragLeave={() => setDragging(false)}
              onDrop={onDrop}
            >
              <div className="document-glyph"><span>DOC</span><i /></div>
              <h2>Drop your document here</h2>
              <p>or click to browse your files</p>
              <span className="browse-button">Choose document <b>↗</b></span>
            </div>
          ) : (
            <div className="file-card">
              <div className="file-preview"><span>DOC</span><i /></div>
              <div className="file-info">
                <span>READY TO PROCESS</span>
                <h2>{file.name}</h2>
                <p>{formatBytes(file.size)} · Stored temporarily on this machine</p>
              </div>
              {status !== "processing" && <button className="icon-button" onClick={reset} aria-label="Remove selected file">×</button>}
            </div>
          )}

          <input
            ref={inputRef}
            className="visually-hidden"
            type="file"
            accept="application/pdf,image/png,image/jpeg,image/webp,.pdf,.png,.jpg,.jpeg,.webp"
            onChange={(event) => chooseFile(event.target.files?.[0])}
          />

          {file && status !== "processing" && status !== "complete" && (
            <button className="primary-button" onClick={processFile}>
              Analyze document <span>→</span>
            </button>
          )}

          {status === "processing" && (
            <div className="processing-card" role="status" aria-live="polite">
              <div className="scanner"><span /></div>
              <div className="processing-copy">
                <span>PROCESSING DOCUMENT</span>
                <h3>{processingStages[stage]}</h3>
                <div className="stage-track">
                  {processingStages.map((_, index) => <i key={index} className={index <= stage ? "active" : ""} />)}
                </div>
              </div>
              <button className="text-button" onClick={() => abortRef.current?.abort()}>Cancel</button>
            </div>
          )}

          {status === "error" && error && (
            <div className="error-message" role="alert"><span>!</span><p>{error}</p></div>
          )}

          <div className="privacy-note">
            <span className="lock-mark">⌁</span>
            <p><strong>Your document stays local.</strong> Only extracted text is sent to OpenRouter for summarization.</p>
          </div>
        </div>

        {result && (
          <div className="result-panel">
            <div className="result-header">
              <div>
                <span className="success-label"><i /> ANALYSIS COMPLETE</span>
                <h2>{result.filename}</h2>
                <p>{result.page_count} {result.page_count === 1 ? "page" : "pages"} processed</p>
              </div>
              <button className="new-button" onClick={reset}>New document</button>
            </div>
            <div className="result-toolbar">
              <div className="tabs" role="tablist" aria-label="Document results">
                <button className={tab === "summary" ? "active" : ""} onClick={() => setTab("summary")} role="tab">Summary</button>
                <button className={tab === "ocr" ? "active" : ""} onClick={() => setTab("ocr")} role="tab">Raw OCR</button>
              </div>
              <div className="result-actions">
                <button onClick={copyResult}>{copied ? "Copied" : "Copy"}</button>
                <button onClick={downloadResult}>Download</button>
              </div>
            </div>
            <div className="result-content">
              {tab === "summary" ? <MarkdownView content={result.final_summary} /> : <pre>{result.raw_ocr_text}</pre>}
            </div>
          </div>
        )}
      </section>

      <footer>
        <span>LOCAL VISION</span><i /> <span>CLOUD REASONING</span><i /> <span>STRUCTURED OUTPUT</span>
        <b>DOCULENS / 2026</b>
      </footer>
    </main>
  );
}
