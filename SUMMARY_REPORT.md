# Final Assessment Report (`SUMMARY_REPORT.md`)

## 1. Executive Summary
We processed the 20-document Persian corporate disclosure and official gazette corpus (`corpus/`) into a two-layer representation:
- **Raw / Hybrid JSON Layer**: per-document JSON files preserving original text/provenance alongside LLM-assisted and RTL-repaired entity structures.
- **SQLite Relational Layer (`entities.db`)**: de-duplicated tables (`documents`, `organisations`, `organisation_aliases`, `people`, `person_aliases`, `relations`, `amounts`, `dates`) designed for idempotent re-runs and single-query relationship lookups.

## 2. Corpus Formats & OCR Handling
- **Official Gazette Notices (`.txt`)**: `doc_02`, `doc_05`, `doc_07`, `doc_10`, `doc_11`, `doc_18`, `doc_19`, `doc_20`.
- **Codal Disclosures & Notices (`.pdf`)**: `doc_04`, `doc_06`, `doc_09`, `doc_12`, `doc_13`, `doc_14`, `doc_15`, `doc_16`, `doc_17` (requiring word-level or character-level RTL repair).
- **Scanned / Image-Based PDF (`doc_08.pdf`)**: Registration notice for **شرکت توسعه اقتصادی آرین** (National ID `10320504669`, Registration `399331`), requiring OCR to turn image/scanned content into Persian text; `run.py` now includes an automatic `ocr_scanned_pdf()` fallback (`pypdfium2` / `pdf2image` + `pytesseract` `-l fas` / `easyocr`) whenever embedded PDF text is absent.
- **Bond License (`.docx`) & Legacy Spreadsheet (`.xls`)**: `doc_01.docx` (25,000,000 million-rial Ijara bond syndicate for Taban Farda Petrochemical) and `doc_03.xls` (binary `.xls` handled via HTML-table / `xlrd` fallback in `run.py` and flagged when unreadable in cloud mode).

## 3. Connected Corporate Network & Outliers
- **Cross-Company Bridge Person**: **منصور سلطانی** (`0035385121`) links **شرکت سرمایه‌گذاری آتیه اندیشان مس** (`doc_20.txt`) and **شرکت تأمین سرمایه کاردان** (`doc_19.txt`, `doc_14.pdf`).
- **Kardan / Bank Tejarat / Taban Farda / Atiyeh Andishan Mes Cluster**: Connects **شرکت تأمین سرمایه کاردان** (`14003835315`), **بانک تجارت** (`10100834460`), **شرکت گروه پتروشیمی تابان فردا** (`doc_01.docx`, `doc_04.pdf`, `doc_12.pdf`, `doc_16.pdf`), and **شرکت سرمایه‌گذاری آتیه اندیشان مس** (`10102835234`).
- **Kian / Asl Brokerage Cluster**: National ID `10101548510` unifies **کارگزاری بورس اثل** (`doc_10.txt`), **کارگزاری بورس آثل** (`doc_07.txt`), and **کارگزاری توسعه معاملات کیان** (`doc_02.txt`, `doc_13.pdf`), linked to **گروه مالی کیان** (`14005764521`) and **گروه مالی گسترش سرمایه کیان** (`14004547890`).
- **Unconnected Outliers**: `doc_05.txt` (**نیرو گستران پارمیدا**), `doc_06.pdf` (**پخش دارویی اکسیر** / `داکسیر`), and `doc_08.pdf` (**توسعه اقتصادی آرین**, scanned/OCR PDF).
