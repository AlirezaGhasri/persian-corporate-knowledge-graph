# persian-corporate-knowledge-graph

# Persian Corporate Knowledge Graph & Entity Extraction Pipeline

An end-to-end Python ETL and NLP pipeline for extracting structured corporate intelligence—**organisations, people, roles, dates, financial amounts, and inter-company connections**—from heterogeneous Persian corporate disclosures (Codal PDFs, Word bond licenses, legacy Excel sheets, scanned notices) and Official Gazette filings.

The pipeline separates **untouched raw provenance (JSON)** from a **clean, de-duplicated relational layer (SQLite)** so every entity and relationship can be traced back to its exact source document while supporting single-query network analysis.

## Key Features

- **Multi-Format Ingestion & Persian RTL Repair**: Reads `.txt`, `.docx`, `.pdf`, and `.xls` files using Python's standard library (with optional `pypdf`/`pdfplumber`/`xlrd` support) and automatically detects and repairs both word-reversed and character-reversed Persian PDF text.
- **Scanned-PDF OCR Fallback**: Automatically renders image-only PDFs (e.g., scanned registration notices) and runs Persian OCR (`pytesseract -l fas` or `easyocr`) when embedded text is absent.
- **Flexible Hybrid / LLM / Rule-Based Extraction**:
  - `hybrid` (default): Combines deterministic Persian normalization & pattern extraction with optional structured JSON extraction via Gemini or OpenAI APIs.
  - `llm`: Schema-enforced LLM JSON extraction (with automatic offline fallback).
  - `rules`: Zero-API-key, deterministic rule-based extraction.
  - `--use-existing-json`: Reuses pre-extracted JSON files from a folder to rebuild the database without re-parsing source documents.
- **Idempotent Entity Resolution**: Resolves company name changes and spelling variants via 11-digit National IDs (`شناسه ملی`), 10-digit personal National Codes (`کد ملی`), normalized canonical keys, and conservative token-subset matching—while guaranteeing zero duplicate rows on repeated runs.

## Architecture

```text
corpus/ (.txt, .pdf, .docx, .xls)
   │
   ▼
[1. Ingestion, RTL Repair & OCR Fallback]
   │
   ▼
[2. Extraction Layer (Hybrid / LLM API / Rules)] ──► raw_extractions/*.json (Untouched Provenance)
   │
   ▼
[3. Entity Resolution & Deduplication]           ──► entities.db (Idempotent SQLite Database)
