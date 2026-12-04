# Decision Log (`DECISIONS.md`)

- **2026-12-04 — Image-Based PDF (`doc_08.pdf`) & OCR Fallback**: Added `ocr_scanned_pdf()` in `run.py` using PDF page rendering (`pypdfium2` / `pdf2image`) and Persian OCR (`pytesseract` `-l fas` / `easyocr`) when standard PDF text extraction returns empty text, and updated `UNDERSTANDING.md`, `CHECK.md`, and `SUMMARY_REPORT.md`.
- **2026-12-04 — Hybrid In-Chat JSON & SQLite Idempotency**: Combined text/RTL preparation with structured JSON generation in chat, fixed SQLite `NULL` uniqueness via `COALESCE` indexes, and verified idempotent re-runs.
