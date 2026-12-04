# Verification Audit (`CHECK.md`)

- **`doc_08.pdf` (Image-Based / Scanned PDF — OCR)**: Registration notice for **شرکت توسعه اقتصادی آرین** (`10320504669`, Reg `399331`), capital increase `1,400,000,000,000` → `2,380,000,000,000` ریال (`1,000` ریال par value), `303,137,029,290` ریال cash via **بانک ایران زمین شعبه الهیه**, and 8 dates. `run.py` now includes an automatic OCR fallback (`ocr_scanned_pdf`) for scanned/image-only PDFs when embedded text is empty.
- **Totals**: 19 text-readable documents extracted + `doc_03.xls` flagged cleanly (`42` unique organisations / `72` aliases, `31` unique people / `38` aliases, `65` relations, `56` dates, `15` amounts).
- **Three Wrong / Failed Extractions**:
  1. Fused PDF table string `ایرانیان حافظ اعتبارسنجیسامان ایرانیان حافظ سامان` (`10103455797`) in `doc_09.pdf` and `doc_14.pdf` due to missing column whitespace.
  2. Shortened shareholder names in `doc_15.pdf` (`شرکت یارانه مس`, `شرکت خدمات فنی و مهندسی کانی مس`) not merged with full legal names in `doc_20.txt` due to missing National IDs in the EGM table.
  3. Table-cell share price `6,510 ریال` in `doc_01.docx` missed by unit-adjacent amount matching because `(ریال)` was in the column header.
