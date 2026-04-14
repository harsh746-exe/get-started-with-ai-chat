from __future__ import annotations

import math
from pathlib import Path
from typing import Any


SUPPORTED_EXTENSIONS = {
    ".txt",
    ".md",
    ".csv",
    ".json",
    ".pdf",
    ".docx",
    ".pptx",
    ".xlsx",
}


def is_supported_extension(file_name: str) -> bool:
    return Path(file_name).suffix.lower() in SUPPORTED_EXTENSIONS


def extract_text_from_path(file_path: Path) -> str:
    ext = file_path.suffix.lower()
    if ext in {".txt", ".md", ".csv", ".json"}:
        return file_path.read_text(encoding="utf-8", errors="ignore")

    if ext == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(str(file_path))
        chunks = [page.extract_text() or "" for page in reader.pages]
        return "\n".join(chunks)

    if ext == ".docx":
        from docx import Document

        doc = Document(str(file_path))
        return "\n".join(p.text for p in doc.paragraphs)

    if ext == ".pptx":
        from pptx import Presentation

        prs = Presentation(str(file_path))
        chunks: list[str] = []
        for slide in prs.slides:
            for shape in slide.shapes:
                if hasattr(shape, "text") and shape.text:
                    chunks.append(shape.text)
        return "\n".join(chunks)

    if ext == ".xlsx":
        from openpyxl import load_workbook

        wb = load_workbook(str(file_path), read_only=True, data_only=True)
        lines: list[str] = []
        for sheet in wb.worksheets:
            lines.append(f"# Sheet: {sheet.title}")
            for row in sheet.iter_rows(values_only=True):
                values = [str(v).strip() for v in row if v is not None and str(v).strip()]
                if values:
                    lines.append(" | ".join(values))
        return "\n".join(lines)

    raise ValueError(f"Unsupported file extension: {ext}")


def normalize_text(text: str) -> str:
    compact = "\n".join(line.strip() for line in text.splitlines())
    compact = "\n".join(line for line in compact.split("\n") if line)
    return compact.strip()


def chunk_text(text: str, chunk_size: int = 1200, overlap: int = 200) -> list[str]:
    if not text:
        return []
    if overlap >= chunk_size:
        overlap = max(0, chunk_size // 4)

    chunks: list[str] = []
    start = 0
    text_len = len(text)
    while start < text_len:
        end = min(start + chunk_size, text_len)
        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= text_len:
            break
        start = max(0, end - overlap)
    return chunks


async def embed_texts(
    embeddings_client: Any,
    model_name: str,
    texts: list[str],
    dimensions: int | None,
) -> list[list[float]]:
    if not texts:
        return []

    # Azure Inference supports list input; fallback to per-item if needed.
    try:
        response = await embeddings_client.embed(
            input=texts,
            model=model_name,
            dimensions=dimensions,
        )
        return [item["embedding"] for item in response["data"]]
    except Exception:
        vectors: list[list[float]] = []
        for text in texts:
            response = await embeddings_client.embed(
                input=text,
                model=model_name,
                dimensions=dimensions,
            )
            vectors.append(response["data"][0]["embedding"])
        return vectors


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    if len(vec_a) != len(vec_b) or not vec_a:
        return -1.0

    dot = 0.0
    norm_a = 0.0
    norm_b = 0.0
    for a, b in zip(vec_a, vec_b):
        dot += a * b
        norm_a += a * a
        norm_b += b * b

    if norm_a == 0 or norm_b == 0:
        return -1.0
    return dot / (math.sqrt(norm_a) * math.sqrt(norm_b))


def rank_chunks_by_similarity(
    query_vector: list[float],
    chunks: list[dict[str, Any]],
    top_k: int = 6,
) -> list[dict[str, Any]]:
    ranked: list[dict[str, Any]] = []
    for chunk in chunks:
        score = cosine_similarity(query_vector, chunk["embedding"])
        if score <= 0:
            continue
        ranked.append({**chunk, "score": score})

    ranked.sort(key=lambda item: item["score"], reverse=True)
    return ranked[:top_k]


def build_retrieval_context(
    ranked_chunks: list[dict[str, Any]],
    max_chars: int = 8000,
) -> tuple[str, list[dict[str, Any]]]:
    context_parts: list[str] = []
    annotations: list[dict[str, Any]] = []
    total = 0

    for i, chunk in enumerate(ranked_chunks, start=1):
        marker = f"[{i}]"
        prefix = f"{marker} File: {chunk['file_name']}\n"
        body = chunk["chunk_text"]
        entry = prefix + body + "\n"
        if total + len(entry) > max_chars:
            break
        context_parts.append(entry)
        total += len(entry)
        annotations.append(
            {
                "id": chunk["chunk_id"],
                "text": marker,
                "file_name": chunk["file_name"],
                "score": round(float(chunk["score"]), 4),
                "attachment_id": chunk["attachment_id"],
            }
        )

    return "\n".join(context_parts).strip(), annotations
