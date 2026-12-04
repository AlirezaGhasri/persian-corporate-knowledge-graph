# Understanding of the Corpus

## What Is in the 20 Files
The `corpus/` folder contains 20 Persian corporate records from two public Iranian sources:
- **8 Official Gazette notices (`doc_02, 05, 07, 10, 11, 18, 19, 20.txt`)**: legal notices of board changes, auditor appointments, and capital increases, with 11-digit corporate National IDs (`شناسه ملی`) and 10-digit personal National Codes (`کد ملی`).
- **10 PDF disclosures (`doc_04, 06, 08, 09, 12, 13, 14, 15, 16, 17.pdf`)**: 9 Codal disclosures with RTL extraction artifacts (word-reversed lines and character-reversed strings) plus **1 image-based / scanned registration notice (`doc_08.pdf`)** requiring OCR (`ocr_scanned_pdf()` fallback added to `run.py`).
- **1 Word document (`doc_01.docx`)**: SEO license for a 25,000,000 million-rial Ijara bond syndicate financing Taban Farda Petrochemical.
- **1 legacy Excel file (`doc_03.xls`)**: binary `.xls` file (140 KB); handled via HTML-table / `xlrd` fallback in `run.py` and flagged transparently when unreadable in cloud mode.

The corpus spans two connected corporate clusters—(1) **Kardan / Bank Tejarat / Taban Farda Petrochemical / Atiyeh Andishan Mes** and (2) **Kian / Asl Brokerage**—plus unconnected outliers (`doc_05`, `doc_06`, and scanned/OCR `doc_08`).

## What I Will Extract and Why
- **Organisations**, **People**, **Relations**, and **Dates & Amounts** so name changes, cross-company board interlocks (such as **منصور سلطانی**), and capital/bond events can be queried cleanly.

## What I Will Leave Aside
Boilerplate signatory/delegation clauses, street addresses, academic degrees, and newspaper choices.

## Three Questions Before Starting
1. **Entity granularity for bank branches & subsidiaries**: Should `بانک تجارت`, `کارگزاری بانک تجارت`, and `بانک ایران زمین شعبه الهیه` remain separate rows or roll up to parent groups?
2. **Temporal validity**: Should historical board roles (1392/1398) be kept alongside newer ones (1402/1404) or filtered to latest?
3. **OCR & binary edge cases (`doc_08.pdf` scanned PDF, `doc_03.xls`)**: Is an automatic OCR fallback for image-based PDFs plus transparent status logging for binary spreadsheets preferred?
