#!/usr/bin/env python3
"""
Persian Corporate Disclosures & Official Gazette Extraction Pipeline.

Supports:
1. Reuse existing pre-extracted JSON files from a folder when `USE_EXISTING_JSON = True` (or `--use-existing-json`).
2. Generate JSON files automatically when `USE_EXISTING_JSON = False` (default), using:
   - `EXTRACTION_MODE = "hybrid"` (default): RTL-repaired text + optional LLM API structured JSON extraction + high-precision rule extraction
   - `EXTRACTION_MODE = "llm"`: LLM API structured JSON extraction (with rule fallback if no API key/SDK is configured)
   - `EXTRACTION_MODE = "rules"`: RTL-repaired text + high-precision rule extraction only (zero API key required)
3. Build/update a normalized SQLite database (`entities.db`) idempotently from the JSON layer.

Supported LLM API providers (when an API key is set):
- Gemini (`GEMINI_API_KEY` or `GOOGLE_API_KEY`, using `google-genai` SDK)
- OpenAI (`OPENAI_API_KEY`, using `openai` SDK)
"""

import argparse
import html
import json
import os
import re
import sqlite3
import sys
import unicodedata
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree as ET

# ---------------------------------------------------------------------------
# Configuration Switch: True -> use existing JSON folder; False -> generate JSON
# ---------------------------------------------------------------------------
USE_EXISTING_JSON: bool = False
EXTRACTION_MODE: str = "hybrid"       # "hybrid" | "llm" | "rules"
LLM_PROVIDER: str = "gemini"          # "gemini" | "openai"
LLM_MODEL: str = "gemini-3.8-flash"

DIGIT_MAP = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
CHAR_MAP = str.maketrans({
    "ي": "ی", "ى": "ی", "ئ": "ی", "ك": "ک", "ة": "ه", "ۀ": "ه",
    "أ": "ا", "إ": "ا", "آ": "آ", "ؤ": "و", "ھ": "ه",
    "‌": " ", "\u200f": "", "\u200e": "", "\ufeff": "",
})

CHAR_REVERSED_MARKERS = ("تکرش", "همسب", "خیرات", "هرامش", "عمجم", "سرزاب", "تكرش", "هسانش")
WORD_REVERSED_MARKERS = (
    "مدیره هیئت", "مدیره هییت", "مدیره هیات",
    "اطلاعیه تاریخ", "شده ثبت سرمایه", "سرمایه افزایش ثبت",
    "مدیرعامل مشخصات", "مدیرعامل تغییر",
)

STOP_ORG_WORDS = {
    "شرکت", "موسسه", "سهامی", "عام", "خاص", "با", "مسئولیت", "مسیولیت", "محدود",
    "خدمات", "بازرگانی", "فنی", "مهندسی", "صنایع", "معادن", "و", "در", "از", "به",
}

EXTRACTION_JSON_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "source_type": {"type": "STRING"},
        "primary_org": {"type": "STRING", "nullable": True},
        "primary_org_nid": {"type": "STRING", "nullable": True},
        "organisations": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "raw_name": {"type": "STRING"},
                    "national_id": {"type": "STRING", "nullable": True},
                    "reg_number": {"type": "STRING", "nullable": True},
                    "ticker": {"type": "STRING", "nullable": True},
                    "legal_form": {"type": "STRING", "nullable": True},
                },
                "required": ["raw_name"],
            },
        },
        "people": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "raw_name": {"type": "STRING"},
                    "national_code": {"type": "STRING", "nullable": True},
                },
                "required": ["raw_name"],
            },
        },
        "relations": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "subject_type": {"type": "STRING"},
                    "subject_name": {"type": "STRING"},
                    "subject_code": {"type": "STRING", "nullable": True},
                    "role": {"type": "STRING"},
                    "object_org": {"type": "STRING"},
                    "object_org_nid": {"type": "STRING", "nullable": True},
                    "representing_org": {"type": "STRING", "nullable": True},
                    "representing_id": {"type": "STRING", "nullable": True},
                    "event_date": {"type": "STRING", "nullable": True},
                },
                "required": ["subject_type", "subject_name", "role", "object_org"],
            },
        },
        "amounts": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "amount_raw": {"type": "STRING"},
                    "amount_rials": {"type": "INTEGER", "nullable": True},
                    "unit": {"type": "STRING"},
                    "context_label": {"type": "STRING"},
                },
                "required": ["amount_raw", "amount_rials", "unit", "context_label"],
            },
        },
        "dates": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "raw_date": {"type": "STRING"},
                    "normalized_jalali": {"type": "STRING"},
                    "context_label": {"type": "STRING"},
                },
                "required": ["raw_date", "normalized_jalali", "context_label"],
            },
        },
    },
    "required": ["source_type", "organisations", "people", "relations", "amounts", "dates"],
}


def normalize_persian(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = text.translate(DIGIT_MAP)
    text = text.translate(CHAR_MAP)
    text = re.sub(r"[ \t]+", " ", text)
    return text


def canonical_key(name: str) -> str:
    s = normalize_persian(name).replace("آ", "ا")
    s = re.sub(r"\([^)]*\)", " ", s)
    for stop in [
        "شرکت سهامی عام", "شرکت سهامی خاص", "با مسئولیت محدود", "با مسیولیت محدود",
        "سهامی عام", "سهامی خاص", "شرکت", "موسسه",
    ]:
        s = re.sub(rf"\b{stop}\b", " ", s)
    s = re.sub(r"[^آ-یa-zA-Z0-9]", "", s)
    return s.strip().lower()


def distinctive_tokens(name: str) -> set[str]:
    s = normalize_persian(name).replace("آ", "ا")
    s = re.sub(r"\([^)]*\)", " ", s)
    toks = re.findall(r"[آ-یa-zA-Z0-9]+", s)
    return {t for t in toks if len(t) >= 2 and t not in STOP_ORG_WORDS}


def fix_char_reversed_line(line: str) -> str:
    rev = line[::-1]
    rev = re.sub(r"[0-9A-Za-z][0-9A-Za-z/.,:%\-]*[0-9A-Za-z]|[0-9A-Za-z]", lambda m: m.group(0)[::-1], rev)
    return rev.translate(str.maketrans("()", ")("))


def fix_word_reversed_line(line: str) -> str:
    return " ".join(reversed(line.split()))


def detect_and_repair_rtl(raw_text: str, ext: str) -> tuple[str, str]:
    norm = unicodedata.normalize("NFKC", raw_text).translate(DIGIT_MAP)
    if ext.lower() != ".pdf":
        return norm, "normal"
    norm_simple = norm.translate(CHAR_MAP)
    if sum(1 for m in CHAR_REVERSED_MARKERS if m in norm_simple) >= 2:
        return "\n".join(fix_char_reversed_line(ln) for ln in norm.splitlines()), "char_reversed_repaired"
    if sum(1 for m in WORD_REVERSED_MARKERS if m in norm_simple) >= 1:
        return "\n".join(fix_word_reversed_line(ln) for ln in norm.splitlines()), "word_reversed_repaired"
    return norm, "normal"


def ocr_scanned_pdf(path: Path) -> tuple[str, str]:
    images = []
    try:
        import pypdfium2 as pdfium
        doc = pdfium.PdfDocument(str(path))
        for page in doc:
            images.append(page.render(scale=2.5).to_pil())
    except ImportError:
        try:
            from pdf2image import convert_from_path
            images = convert_from_path(str(path), dpi=200)
        except ImportError:
            return "", "unreadable_scanned_pdf_missing_renderer"
    except Exception:
        return "", "unreadable_scanned_pdf_render_error"

    if not images:
        return "", "unreadable_scanned_pdf_no_pages"

    try:
        import pytesseract
        joined = "\n".join(pytesseract.image_to_string(img, lang="fas") for img in images).strip()
        if joined:
            return joined, "ok_ocr_tesseract_fas"
    except Exception:
        pass

    try:
        import easyocr
        import numpy as np
        reader = easyocr.Reader(["fa", "en"], gpu=False)
        joined = "\n".join(" ".join(reader.readtext(np.array(img), detail=0)) for img in images).strip()
        if joined:
            return joined, "ok_ocr_easyocr"
    except Exception:
        pass

    return "", "unreadable_scanned_pdf_missing_ocr_engine"


class _HTMLTableTextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.chunks = []
    def handle_data(self, data):
        t = data.strip()
        if t:
            self.chunks.append(t)
    def handle_endtag(self, tag):
        if tag in ("tr", "p", "div", "br", "li", "h1", "h2", "h3", "h4"):
            self.chunks.append("\n")
        elif tag in ("td", "th"):
            self.chunks.append(" | ")


def read_docx(path: Path) -> tuple[str, str]:
    if not zipfile.is_zipfile(path):
        return path.read_text(encoding="utf-8", errors="replace"), "ok_text_fallback"
    with zipfile.ZipFile(path) as zf:
        xml_bytes = zf.read("word/document.xml")
    root = ET.fromstring(xml_bytes)
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    lines = ["".join(t.text for t in p.findall(".//w:t", ns) if t.text) for p in root.findall(".//w:p", ns)]
    return "\n".join(ln for ln in lines if ln), "ok"


def read_pdf(path: Path) -> tuple[str, str]:
    if not path.read_bytes()[:8].startswith(b"%PDF"):
        return path.read_text(encoding="utf-8", errors="replace"), "ok_text_fallback"
    for mod in ("pypdf", "pdfplumber"):
        try:
            if mod == "pypdf":
                import pypdf
                text = "\n".join((p.extract_text() or "") for p in pypdf.PdfReader(str(path)).pages)
            else:
                import pdfplumber
                with pdfplumber.open(str(path)) as pdf:
                    text = "\n".join((p.extract_text() or "") for p in pdf.pages)
            if text.strip():
                return text, f"ok_{mod}"
            return ocr_scanned_pdf(path)
        except ImportError:
            continue
    return ocr_scanned_pdf(path)


def read_xls(path: Path) -> tuple[str, str]:
    raw_bytes = path.read_bytes()
    for enc in ("utf-8", "utf-16", "windows-1256"):
        try:
            decoded = raw_bytes.decode(enc)
            if "<html" in decoded.lower() or "<table" in decoded.lower():
                parser = _HTMLTableTextExtractor()
                parser.feed(html.unescape(decoded))
                return "".join(parser.chunks), "ok_html_xls"
        except Exception:
            continue
    try:
        import xlrd
        wb = xlrd.open_workbook(str(path))
        lines = []
        for sheet in wb.sheets():
            lines.append(f"--- Sheet: {sheet.name} ---")
            for r in range(sheet.nrows):
                vals = [str(sheet.cell_value(r, c)).strip() for c in range(sheet.ncols) if str(sheet.cell_value(r, c)).strip()]
                if vals:
                    lines.append(" | ".join(vals))
        return "\n".join(lines), "ok_xlrd"
    except Exception:
        return "", "unreadable_binary_xls"


def read_document(path: Path) -> tuple[str, str]:
    ext = path.suffix.lower()
    if ext == ".txt": return path.read_text(encoding="utf-8", errors="replace"), "ok"
    if ext == ".docx": return read_docx(path)
    if ext == ".pdf": return read_pdf(path)
    if ext in (".xls", ".xlsx"): return read_xls(path)
    return path.read_text(encoding="utf-8", errors="replace"), "ok_unknown_ext"


# ---------------------------------------------------------------------------
# LLM API Structured JSON Section (Gemini & OpenAI)
# ---------------------------------------------------------------------------

LLM_SYSTEM_PROMPT = (
    "You are a precise Persian corporate disclosure and official gazette information extractor. "
    "Extract organisations (with 11-digit شناسه ملی when present), people (with 10-digit کد ملی when present), "
    "relations (subject, role, target organisation, representing organisation/ID, Jalali date), "
    "amounts (in integer Rials when possible), and Jalali dates (YYYY/MM/DD). "
    "Never invent IDs or names not supported by the document."
)


def extract_with_llm_api(doc_name: str, norm_text: str, provider: str = LLM_PROVIDER, model: str = LLM_MODEL) -> dict | None:
    prov = (provider or "gemini").lower()
    if prov == "gemini":
        api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if not api_key:
            return None
        try:
            from google import genai
            from google.genai import types
            client = genai.Client(api_key=api_key)
            resp = client.models.generate_content(
                model=model,
                contents=f"Document: {doc_name}\n\nText:\n{norm_text}",
                config=types.GenerateContentConfig(
                    system_instruction=LLM_SYSTEM_PROMPT,
                    response_mime_type="application/json",
                    response_schema=EXTRACTION_JSON_SCHEMA,
                    temperature=0.0,
                ),
            )
            parsed = json.loads(resp.text)
            if isinstance(parsed, dict):
                parsed["doc_name"] = doc_name
                parsed.setdefault("primary_org_nid", None)
                return parsed
        except Exception:
            return None

    elif prov == "openai":
        api_key = os.environ.get("OPENAI_API_KEY")
        if not api_key:
            return None
        try:
            from openai import OpenAI
            client = OpenAI(api_key=api_key)
            resp = client.chat.completions.create(
                model=model if not model.startswith("gemini") else "gpt-4o-mini",
                temperature=0.0,
                response_format={
                    "type": "json_schema",
                    "json_schema": {
                        "name": "persian_corporate_extraction",
                        "strict": False,
                        "schema": EXTRACTION_JSON_SCHEMA,
                    },
                },
                messages=[
                    {"role": "system", "content": LLM_SYSTEM_PROMPT},
                    {"role": "user", "content": f"Document: {doc_name}\n\nText:\n{norm_text}"},
                ],
            )
            content = resp.choices[0].message.content or "{}"
            parsed = json.loads(content)
            if isinstance(parsed, dict):
                parsed["doc_name"] = doc_name
                parsed.setdefault("primary_org_nid", None)
                return parsed
        except Exception:
            return None

    return None


# ---------------------------------------------------------------------------
# High-Precision Rule-Based Extractor & Hybrid Merger
# ---------------------------------------------------------------------------

def normalize_jalali_date(raw_date: str) -> str:
    parts = re.split(r"[/\-]", raw_date.translate(DIGIT_MAP).strip())
    if len(parts) != 3: return raw_date
    a, b, c = parts
    if len(a) == 4 and a.startswith(("13", "14")): y, m, d = a, b.zfill(2), c.zfill(2)
    elif len(c) == 4 and c.startswith(("13", "14")): d, m, y = a.zfill(2), b.zfill(2), c
    elif len(c) == 2: y, d, m = ("13" if int(c) >= 50 else "14") + c, a.zfill(2), b.zfill(2)
    else: return raw_date
    return f"{y}/{m}/{d}"


def parse_amount_to_rials(num_str: str, unit: str) -> int | None:
    clean = num_str.translate(DIGIT_MAP).replace(",", "").replace("،", "").strip()
    if re.match(r"^\d+\.\d{3}$", clean): clean = clean.replace(".", "")
    try: val = float(clean)
    except ValueError: return None
    u = normalize_persian(unit)
    if "میلیارد" in u: return int(round(val * 1_000_000_000))
    if "میلیون" in u: return int(round(val * 1_000_000))
    return int(round(val))


def clean_org_name(name: str) -> str:
    s = normalize_persian(name).strip(" :،؛.-()\n\t")
    # Fix known PDF spacing glitches
    s = s.replace("پرداز شگران", "پردازشگران")
    s = re.sub(r"\s*\([^)]*\)\s*", " ", s)
    s = re.sub(r"\s+(?:به|از|در|و)$", "", s)
    s = re.sub(r"\s*\([^)]*$", "", s)
    return re.sub(r"\s+", " ", s).strip(" :،؛.-")


def clean_person_name(name: str) -> str:
    s = normalize_persian(name).strip(" :،؛.-()\n\t")
    # Strip leading conjunctions, titles, and role prefixes cleanly
    s = re.sub(
        r"^(?:(?:و|به عنوان|بعنوان|عنوان|رییس مجمع|رئیس مجمع|ناظر مجمع|دبیر مجمع|منشی مجمع|نظار|ناظر|مجمع|آقای/خانم|خانم/آقای|آقایان|آقای|خانم|اقای)\s+)+",
        "",
        s,
    )
    return re.sub(r"\s+", " ", s).strip()


def clean_ticker(raw_ticker: str) -> str:
    t = normalize_persian(raw_ticker).strip()
    # In word-reversed lines, ") ... (" gets flipped; extract primary ticker token
    t = t.split("(")[0].split(")")[0].strip(" :،؛.-")
    return t


def deduplicate_table_org(seg: str) -> str:
    """Split duplicated 'Old Legal Member' + 'New Legal Member' strings in Codal PDF tables."""
    s = seg.strip()
    # Fix zero-whitespace fused PDF boundary (e.g., اعتبارسنجیسامان -> اعتبارسنجی سامان)
    s = re.sub(r"(اعتبارسنجی)(سامان|ایرانیان)", r"\1 \2", s)
    s = s.replace("اعتبارسنجیصلاحیت", " ")
    s = re.split(r"(?:صلاحیت|تاییدشده|تایید|\n)", s)[-1].strip()
    words = s.split()
    half = len(words) // 2
    if half > 0 and words[:half] == words[half:2 * half]:
        return " ".join(words[:half])
    # Fallback: if first word repeats near the middle, split there
    if len(words) >= 6:
        for i in range(2, len(words) - 1):
            if words[:i] == words[i:2 * i]:
                return " ".join(words[:i])
    return s


def add_raw(records: list, doc: str, etype: str, text: str, pos: int, full_text: str, extra: dict | None = None):
    rec = {
        "doc": doc, "type": etype, "text": text, "position": pos,
        "context": full_text[max(0, pos - 35):min(len(full_text), pos + len(text) + 35)].replace("\n", " "),
    }
    if extra: rec["meta"] = extra
    records.append(rec)


def extract_with_rules(doc_name: str, norm_text: str, orientation: str) -> tuple[list[dict], dict]:
    raw_records = []
    structured = {
        "doc_name": doc_name, "source_type": "unknown", "orientation": orientation,
        "primary_org": None, "primary_org_nid": None,
        "organisations": [], "people": [], "relations": [], "amounts": [], "dates": [],
    }

    if "روزنامه رسمی" in norm_text or "اداره ثبت شرکت" in norm_text or "آگهی تغییرات شرکت" in norm_text:
        structured["source_type"] = "official_gazette"
    elif "اطلاعیه صدور مجوز انتشار اوراق" in norm_text:
        structured["source_type"] = "seo_bond_license"
    elif any(k in norm_text for k in (
        "افشای اطلاعات با اهمیت", "اهمیت با اطلاعات افشای",
        "ترکیب اعضای هییت مدیره", "ترکیب اعضای هیئت مدیره", "معرفی / تغییر",
        "افزایش سرمایه", "مجمع عمومی", "مشخصات مدیرعامل", "خلصه تصمیمات"
    )):
        structured["source_type"] = "codal_disclosure"

    # --- Dates ---
    for m in re.finditer(r"(?<!\d)(\d{4}/\d{1,2}/\d{1,2}|\d{1,2}/\d{1,2}/\d{2,4})(?!\d)", norm_text):
        raw_d = m.group(1)
        if len(raw_d.split("/")) == 3:
            norm_d = normalize_jalali_date(raw_d)
            yr, mo, dy = map(int, norm_d.split("/"))
            if 1300 <= yr <= 1450 and 1 <= mo <= 12 and 1 <= dy <= 31:
                pre = norm_text[max(0, m.start() - 45):m.start()]
                post = norm_text[m.end():min(len(norm_text), m.end() + 30)]
                label = "date"
                if "انتشار" in pre or "انتشار" in post: label = "publication_date"
                elif any(w in pre for w in ("هییت مدیره", "هیات مدیره", "هیئت مدیره")): label = "board_meeting_date"
                elif "مجمع عمومی فوق العاده" in pre: label = "egm_date"
                elif "مجمع عمومی عادی" in pre: label = "agm_date"
                elif "مجوز" in pre or "تاییدیه" in pre: label = "seo_permit_date"
                elif "سال مالی" in pre or "منتهی به" in pre: label = "fiscal_year_end"
                elif "ثبت" in pre: label = "registration_date"
                elif "صدور" in pre: label = "issue_date"
                add_raw(raw_records, doc_name, "date", raw_d, m.start(), norm_text, {"normalized": norm_d, "label": label})
                structured["dates"].append({"raw_date": raw_d, "normalized_jalali": norm_d, "context_label": label})

    primary_date = None
    for pref in ("board_meeting_date", "egm_date", "agm_date", "registration_date", "publication_date", "date"):
        for d in structured["dates"]:
            if d["context_label"] == pref:
                primary_date = d["normalized_jalali"]
                break
        if primary_date: break

    # --- Amounts ---
    for m in re.finditer(r"(\d[\d,،.]{0,20})\s*(میلیارد\s*ریال|میلیون\s*ریال|ریال)", norm_text):
        rials = parse_amount_to_rials(m.group(1), m.group(2))
        if rials and rials >= 1000:
            raw_amt = m.group(0).strip()
            pre = norm_text[max(0, m.start() - 50):m.start()]
            label = "amount"
            if "سرمایه" in pre or "افزایش" in pre: label = "capital_amount"
            elif "اوراق اجاره" in pre or "ارزش کل" in pre: label = "bond_amount"
            elif "گواهی" in pre or "پرداخت" in pre: label = "cash_payment"
            elif "اسمی" in pre or "سهم" in pre: label = "par_value"
            add_raw(raw_records, doc_name, "amount", raw_amt, m.start(), norm_text, {"rials": rials, "label": label})
            structured["amounts"].append({"amount_raw": raw_amt, "amount_rials": rials, "unit": m.group(2).strip(), "context_label": label})

    cap_codal = re.search(r"سرمایه ثبت شده\s*:\s*(\d[\d,،]*)", norm_text)
    if cap_codal:
        rials = parse_amount_to_rials(cap_codal.group(1), "میلیون ریال")
        add_raw(raw_records, doc_name, "amount", cap_codal.group(0), cap_codal.start(), norm_text, {"rials": rials, "label": "registered_capital_million_rials"})
        structured["amounts"].append({"amount_raw": cap_codal.group(0), "amount_rials": rials, "unit": "میلیون ریال (کدال)", "context_label": "registered_capital"})

    # Table-header unit amounts (e.g., doc_01.docx pipe-delimited table: | 6،510 | 25،000،000)
    if "حداقل قیمت سه ماهه (ریال)" in norm_text:
        m_tbl = re.search(r"\|\s*[\d,،]+\s*\|\s*([\d,،]{3,10})\s*\|", norm_text)
        if m_tbl:
            raw_p = m_tbl.group(1).strip()
            rials = parse_amount_to_rials(raw_p, "ریال")
            if rials and rials >= 100:
                add_raw(raw_records, doc_name, "amount", f"{raw_p} ریال", m_tbl.start(1), norm_text, {"rials": rials, "label": "quarterly_min_share_price"})
                structured["amounts"].append({"amount_raw": f"{raw_p} ریال", "amount_rials": rials, "unit": "ریال", "context_label": "quarterly_min_share_price"})

    # --- Primary Organisation ---
    gaz_hdr = re.search(
        r"آگهی تغییرات\s+(?:شرکت\s+)?(?P<name>[^\n]+?)\s*(?:شرکت\s+)?(?P<form>سهامی\s*(?:خاص|عام)|با\s*مسئولیت\s*محدود)\s*(?:به\s*)?شماره ثبت\s*(?P<reg>\d+)\s*(?:و\s*)?شناسه ملی\s*(?P<nid>\d{11})",
        norm_text
    )
    if gaz_hdr:
        p_name = clean_org_name("شرکت " + gaz_hdr.group("name"))
        structured["primary_org"], structured["primary_org_nid"] = p_name, gaz_hdr.group("nid")
        add_raw(raw_records, doc_name, "organisation", gaz_hdr.group("name").strip(), gaz_hdr.start("name"), norm_text, {"national_id": gaz_hdr.group("nid"), "reg_number": gaz_hdr.group("reg")})
        structured["organisations"].append({"raw_name": p_name, "national_id": gaz_hdr.group("nid"), "reg_number": gaz_hdr.group("reg"), "ticker": None, "legal_form": clean_org_name(gaz_hdr.group("form"))})

    if not structured["primary_org"]:
        codal_hdr = re.search(r"(شرکت\s+[^-\n:]+?)\s*-\s*نماد\s*:\s*([^\n]+)", norm_text)
        if codal_hdr:
            p_name = clean_org_name(codal_hdr.group(1))
            tick = clean_ticker(codal_hdr.group(2))
            structured["primary_org"] = p_name
            add_raw(raw_records, doc_name, "organisation", p_name, codal_hdr.start(1), norm_text, {"ticker": tick})
            structured["organisations"].append({"raw_name": p_name, "national_id": None, "reg_number": None, "ticker": tick, "legal_form": None})

    if not structured["primary_org"]:
        m_name = re.search(r"نام شرکت\s*:\s*([^\n:]+?)(?:\s+تاریخ|\n|$)", norm_text)
        m_comp = re.search(r"شرکت\s*:\s*([^\n:]{4,}?)(?:\s+سرمایه|\s+نماد|\s+کد|\n|$)", norm_text)
        m_egm_org = re.search(r"([آ-ی ]{6,50}?)\s+شماره پیگیری\s*:", norm_text)
        m_nid = re.search(r"شناسه ملی\s*:\s*(\d{11})", norm_text)
        m_tick = re.search(r"نماد\s*:\s*([^\n:]+?)(?:\s+سرمایه|\s+کد|\s+موضوع|\n|$)", norm_text)
        m_use = m_name or m_comp or m_egm_org
        if m_use:
            p_name = clean_org_name(m_use.group(1))
            if canonical_key(p_name):
                if not p_name.startswith("شرکت") and "موسسه" not in p_name: p_name = "شرکت " + p_name
                p_nid = m_nid.group(1) if m_nid else None
                ticker = clean_ticker(m_tick.group(1)) if m_tick else None
                structured["primary_org"], structured["primary_org_nid"] = p_name, p_nid
                add_raw(raw_records, doc_name, "organisation", m_use.group(1).strip(), m_use.start(1), norm_text, {"national_id": p_nid, "ticker": ticker})
                structured["organisations"].append({"raw_name": p_name, "national_id": p_nid, "reg_number": None, "ticker": ticker, "legal_form": None})

    # --- SEO Bond License (doc_01.docx) ---
    if structured["source_type"] == "seo_bond_license":
        role_patterns = [
            (r"به منظور تامین مالی\s+(شرکت\s+[^(\n]+?)\s*(?:\(([^)]+)\))?\s+در این سازمان", "بانی (تامین مالی شده)"),
            (r"ناشر\s*:\s*(شرکت\s+[^(\n،]+)\s*(?:\(([^)]+)\))?", "ناشر اوراق اجاره"),
            (r"سهام\s+(شرکت\s+[^(\n|]+)\s*(?:\(([^)]+)\))?", "شرکت پایه سهام"),
            (r"ضامن\s*:\s*([^(\n،؛]+)\s*(?:\(([^)]+)\))?[،؛\n]", "ضامن"),
            (r"حسابرس\s*:\s*([^(\n،؛]+)\s*(?:\(([^)]+)\))?[،؛\n]", "حسابرس"),
            (r"عامل فروش\s*:\s*([^(\n،؛]+)\s*(?:\(([^)]+)\))?[،؛\n]", "عامل فروش"),
            (r"عامل پرداخت\s*:\s*([^(\n،؛]+)\s*(?:\(([^)]+)\))?[،؛\n]", "عامل پرداخت"),
        ]
        sponsor_org = None
        for pat, role in role_patterns:
            m = re.search(pat, norm_text)
            if m:
                org_n = clean_org_name(m.group(1))
                form = clean_org_name(m.group(2)) if m.lastindex and m.lastindex >= 2 and m.group(2) else None
                if not canonical_key(org_n): continue
                add_raw(raw_records, doc_name, "organisation", org_n, m.start(1), norm_text, {"role": role})
                structured["organisations"].append({"raw_name": org_n, "national_id": None, "reg_number": None, "ticker": None, "legal_form": form})
                if "بانی" in role:
                    sponsor_org = structured["primary_org"] = org_n
                elif sponsor_org:
                    structured["relations"].append({"subject_type": "organisation", "subject_name": org_n, "subject_code": None, "role": role, "object_org": sponsor_org, "object_org_nid": None, "representing_org": None, "representing_id": None, "event_date": primary_date})
        for label_kw, role in [("متعهدین پذیره نویسی", "متعهد پذیره نویسی"), ("بازارگردانان", "بازارگردان")]:
            m_syn = re.search(rf"{label_kw}\s*:\s*([^\n؛]+)", norm_text)
            if m_syn and sponsor_org:
                for m_o in re.finditer(r"((?:شرکت|صندوق)\s+[^،؛()]+?)(?:\s*\(([^)]+)\))?(?=\s*(?:،|و\s+شرکت|و\s+صندوق|؛|$))", m_syn.group(1)):
                    org_n = clean_org_name(m_o.group(1))
                    if not canonical_key(org_n): continue
                    add_raw(raw_records, doc_name, "organisation", org_n, m_syn.start(1) + m_o.start(1), norm_text, {"role": role})
                    structured["organisations"].append({"raw_name": org_n, "national_id": None, "reg_number": None, "ticker": None, "legal_form": m_o.group(2)})
                    structured["relations"].append({"subject_type": "organisation", "subject_name": org_n, "subject_code": None, "role": role, "object_org": sponsor_org, "object_org_nid": None, "representing_org": None, "representing_id": None, "event_date": primary_date})

    # --- Official Gazette People, Representatives & Auditors ---
    if structured["source_type"] == "official_gazette" and structured["primary_org"]:
        p_org, p_nid, matched_codes = structured["primary_org"], structured["primary_org_nid"], set()
        for pat in [
            r"(?:(?:آقای|خانم)\s+)?(?P<person>[آ-ی ]{4,35}?)\s+(?:با\s*)?(?:کد\s*ملی|کدملی|شماره\s*ملی)\s*(?P<ncode>\d{10})\s+نماینده\s+(?P<rep_org>(?:شرکت|بانک|موسسه|گروه)[^،.\n]+?)\s+به\s*سمت\s+(?P<role>[^،.\n]+?)(?=\s+(?:و\s+|انتخاب|$))",
            r"(?:آقای|خانم)\s+(?P<person>[آ-ی ]{4,35}?)\s+(?:با\s*|به\s*)?(?:کد\s*ملی|کدملی|شماره\s*ملی)\s*(?P<ncode>\d{10})\s+به\s*سمت\s+(?P<role>[^،.\n]+?)\s+به\s*نمایندگی\s*(?:از\s*)?(?P<rep_org>(?:موسسه|شرکت|بانک|گروه)[^0-9\n]+?)\s*(?:شماره\s*ملی|شناسه\s*ملی)\s*(?P<rep_id>\d{11})",
            r"(?:آقای|خانم)\s+(?P<person>[آ-ی ]{4,35}?)\s+(?:با\s*|به\s*)?(?:کد\s*ملی|کدملی|شماره\s*ملی)\s*(?P<ncode>\d{10})\s+به\s*نمایندگی\s*از\s*(?P<rep_org>[^0-9\n]+?)\s*به\s*شناسه\s*ملی\s*(?P<rep_id>\d{11})\s*(?:به\s*سمت\s*)?(?P<role>[^،.\n]+?)(?=\s*(?:و\s*آقای|و\s*خانم|تا\s+تاریخ|انتخاب|$))",
            r"(?:آقای|خانم)\s+(?P<person>[آ-ی ]{4,35}?)\s+(?:با\s*|به\s*)?(?:کد\s*ملی|کدملی|شماره\s*ملی|ک\s*م)\s*(?P<ncode>\d{10})\s+(?:به\s*سمت|به\s*عنوان|بعنوان)\s+(?P<role>[^،.\n]+?)(?=\s*(?:و\s*آقای|و\s*خانم|برای\s+مدت|انتخاب|شرکت\s+برای|$))",
        ]:
            for m in re.finditer(pat, norm_text):
                ncode = m.group("ncode")
                if ncode in matched_codes: continue
                matched_codes.add(ncode)
                pname, role = clean_person_name(m.group("person")), m.group("role").strip()
                rep_org = clean_org_name(m.group("rep_org")) if "rep_org" in m.groupdict() else None
                rep_id = m.group("rep_id") if "rep_id" in m.groupdict() else None
                add_raw(raw_records, doc_name, "person", pname, m.start("person"), norm_text, {"national_code": ncode, "role": role})
                structured["people"].append({"raw_name": pname, "national_code": ncode})
                if rep_org:
                    add_raw(raw_records, doc_name, "organisation", rep_org, m.start("rep_org"), norm_text, {"national_id": rep_id} if rep_id else {"role": "عضو حقوقی هیئت مدیره"})
                    structured["organisations"].append({"raw_name": rep_org, "national_id": rep_id, "reg_number": None, "ticker": None, "legal_form": None})
                structured["relations"].append({"subject_type": "person", "subject_name": pname, "subject_code": ncode, "role": role, "object_org": p_org, "object_org_nid": p_nid, "representing_org": rep_org, "representing_id": rep_id, "event_date": primary_date})

        for m in re.finditer(r"(?P<org>موسسه\s+حسابرسی[^0-9\n]+?)\s*(?:به\s*شناسه\s*ملی|شناسه\s*ملی|ش\s*م)\s*(?P<nid>\d{11})\s*(?:به\s*عنوان|بعنوان)?\s*(?P<role>بازرس\s*(?:اصلی|علی\s*البدل))", norm_text):
            org_n, nid, role = clean_org_name(m.group("org")), m.group("nid"), m.group("role").strip()
            add_raw(raw_records, doc_name, "organisation", org_n, m.start("org"), norm_text, {"national_id": nid, "role": role})
            structured["organisations"].append({"raw_name": org_n, "national_id": nid, "reg_number": None, "ticker": None, "legal_form": "موسسه"})
            structured["relations"].append({"subject_type": "organisation", "subject_name": org_n, "subject_code": nid, "role": role, "object_org": p_org, "object_org_nid": p_nid, "representing_org": None, "representing_id": None, "event_date": primary_date})

        m_bank = re.search(r"بانک\s+[آ-ی ]{3,30}?(?:شعبه\s+[آ-ی ]{3,20})?(?=\s+پرداخت)", norm_text)
        if m_bank:
            bnk = clean_org_name(m_bank.group(0))
            add_raw(raw_records, doc_name, "organisation", bnk, m_bank.start(), norm_text, {"role": "بانک عامل افزایش سرمایه"})
            structured["organisations"].append({"raw_name": bnk, "national_id": None, "reg_number": None, "ticker": None, "legal_form": "بانک"})
            structured["relations"].append({"subject_type": "organisation", "subject_name": bnk, "subject_code": None, "role": "بانک عامل افزایش سرمایه", "object_org": p_org, "object_org_nid": p_nid, "representing_org": None, "representing_id": None, "event_date": primary_date})

    # --- Codal Disclosures ---
    if structured["source_type"] == "codal_disclosure" and structured["primary_org"]:
        p_org, p_nid = structured["primary_org"], structured["primary_org_nid"]
        if "مشخصات مدیرعامل" in norm_text or "تغییر مدیرعامل" in norm_text:
            m_ceo = re.search(r"(?:کارشناسی|ارشد|دکترا|مدیریت)[ آ-ی]*?(?P<ncode>\d{10})\s+(?P<name>[آ-ی ]{4,35}?)(?:\n|$)", norm_text) or re.search(r"(?P<name>[آ-ی ]{4,35}?)\s+(?P<ncode>\d{10})\s+(?:کارشناسی|دکترا)", norm_text)
            if m_ceo:
                pname, ncode = clean_person_name(m_ceo.group("name")), m_ceo.group("ncode")
                add_raw(raw_records, doc_name, "person", pname, m_ceo.start("name"), norm_text, {"national_code": ncode, "role": "مدیرعامل"})
                structured["people"].append({"raw_name": pname, "national_code": ncode})
                structured["relations"].append({"subject_type": "person", "subject_name": pname, "subject_code": ncode, "role": "مدیرعامل", "object_org": p_org, "object_org_nid": p_nid, "representing_org": None, "representing_id": None, "event_date": primary_date})

        if re.search(r"\b10\d{9}\b", norm_text) and any(w in norm_text for w in ("هییت مدیره", "هیات مدیره", "هیئت مدیره")):
            for m_id in re.finditer(r"\b(1[04]\d{9})\b", norm_text):
                nid = m_id.group(1)
                seg_before = norm_text[max(0, m_id.start() - 135):m_id.start()]
                legal_org = clean_org_name(deduplicate_table_org(seg_before))
                if legal_org and canonical_key(legal_org):
                    add_raw(raw_records, doc_name, "organisation", legal_org, max(0, m_id.start() - len(legal_org)), norm_text, {"national_id": nid})
                    structured["organisations"].append({"raw_name": legal_org, "national_id": nid, "reg_number": None, "ticker": None, "legal_form": None})
                seg_after = norm_text[m_id.end():min(len(norm_text), m_id.end() + 180)]
                m_role = re.search(r"(نایب رییس هییت مدیره|رییس هییت مدیره|عضو هییت مدیره|نایب رئیس هیئت مدیره|رئیس هیئت مدیره|عضو هیئت مدیره)", seg_after)
                role = m_role.group(1).replace("هییت", "هیئت").replace("رییس", "رئیس") if m_role else "عضو هیئت مدیره"
                rep_zone = seg_after[:m_role.start()] if m_role else seg_after[:80]
                m_nc = re.search(r"\b(\d{10})\b", rep_zone)
                ncode = m_nc.group(1) if m_nc else None
                rep_clean = re.sub(r"فاقد\s+نماینده", "", rep_zone[:m_nc.start()].strip() if m_nc else rep_zone.strip()).strip()
                rwords = rep_clean.split()
                rhalf = len(rwords) // 2
                if rhalf >= 2 and rwords[:rhalf] == rwords[rhalf:2 * rhalf]:
                    rep_name = " ".join(rwords[:rhalf])
                elif len(rwords) >= 6 and ncode:
                    old_rep = clean_person_name(" ".join(rwords[:3]))
                    rep_name = " ".join(rwords[3:])
                    add_raw(raw_records, doc_name, "person", old_rep, m_id.end(), norm_text, {"role": f"نماینده قبلی ({role})"})
                    structured["people"].append({"raw_name": old_rep, "national_code": None})
                    structured["relations"].append({"subject_type": "person", "subject_name": old_rep, "subject_code": None, "role": f"نماینده قبلی ({role})", "object_org": p_org, "object_org_nid": p_nid, "representing_org": legal_org, "representing_id": nid, "event_date": primary_date})
                else:
                    rep_name = rep_clean
                rep_name = clean_person_name(rep_name)
                if rep_name and len(rep_name) >= 4:
                    add_raw(raw_records, doc_name, "person", rep_name, m_id.end(), norm_text, {"national_code": ncode, "role": role})
                    structured["people"].append({"raw_name": rep_name, "national_code": ncode})
                    structured["relations"].append({"subject_type": "person", "subject_name": rep_name, "subject_code": ncode, "role": role, "object_org": p_org, "object_org_nid": p_nid, "representing_org": legal_org, "representing_id": nid, "event_date": primary_date})

        if re.search(r"شماره\s*ملی\s*\d{10}", norm_text) and ("مجمع" in norm_text):
            for line in norm_text.splitlines():
                m_p = re.search(r"(?P<name>[آ-ی ]{4,45}?)\s+با\s*شماره\s*ملی\s*(?P<ncode>\d{10})", line)
                if not m_p: continue
                pname = clean_person_name(m_p.group("name"))
                ncode = m_p.group("ncode")
                role = "رئیس مجمع" if ("رییس مجمع" in line or "رئیس مجمع" in line) else ("دبیر مجمع" if ("دبیر مجمع" in line or "منشی مجمع" in line) else ("ناظر مجمع" if ("نظار" in line or "ناظر" in line) else "عضو هیئت رئیسه مجمع"))
                m_rep = re.search(r"نمایندگی\s*از\s*((?:موسسه|شرکت)[^\n()]+?)(?:\s+به عنوان|\s+آقای|\s*\)|\s*$)", line)
                rep_org = clean_org_name(m_rep.group(1)) if m_rep else None
                pos = max(0, norm_text.find(ncode))
                add_raw(raw_records, doc_name, "person", pname, pos, norm_text, {"national_code": ncode, "role": role})
                structured["people"].append({"raw_name": pname, "national_code": ncode})
                if rep_org and canonical_key(rep_org):
                    add_raw(raw_records, doc_name, "organisation", rep_org, pos, norm_text, {"role": "سهامدار"})
                    structured["organisations"].append({"raw_name": rep_org, "national_id": None, "reg_number": None, "ticker": None, "legal_form": None})
                structured["relations"].append({"subject_type": "person", "subject_name": pname, "subject_code": ncode, "role": role, "object_org": p_org, "object_org_nid": p_nid, "representing_org": rep_org, "representing_id": None, "event_date": primary_date})
            for m_sh in re.finditer(r"((?:موسسه|شرکت|سرمایه گذاری)[^\d\n%]+?)\s+(\d{3,12})\s+(\d+(?:\.\d+)?)\s*%", norm_text):
                sh_org, pct = clean_org_name(m_sh.group(1)), m_sh.group(3)
                if len(sh_org) > 5 and canonical_key(sh_org) and "جمع" not in sh_org:
                    add_raw(raw_records, doc_name, "organisation", sh_org, m_sh.start(1), norm_text, {"role": f"سهامدار ({pct}%)"})
                    structured["organisations"].append({"raw_name": sh_org, "national_id": None, "reg_number": None, "ticker": None, "legal_form": None})
                    structured["relations"].append({"subject_type": "organisation", "subject_name": sh_org, "subject_code": None, "role": f"سهامدار ({pct}%)", "object_org": p_org, "object_org_nid": p_nid, "representing_org": None, "representing_id": None, "event_date": primary_date})

        if "افشای اطلاعات با اهمیت" in norm_text or "اهمیت با اطلاعات افشای" in norm_text:
            for m_mo in re.finditer(r"(شرکت\s+(?:پترو\s*پالایش\s*کنگان|ملی\s*نفت\s*کش\s*ایران))", norm_text):
                mo_name = clean_org_name(m_mo.group(1))
                add_raw(raw_records, doc_name, "organisation", mo_name, m_mo.start(1), norm_text, {"role": "شرکت مرتبط در افشای سود سهام"})
                structured["organisations"].append({"raw_name": mo_name, "national_id": None, "reg_number": None, "ticker": None, "legal_form": None})
                structured["relations"].append({"subject_type": "organisation", "subject_name": mo_name, "subject_code": None, "role": "شرکت مرتبط در افشای سود سهام", "object_org": p_org, "object_org_nid": p_nid, "representing_org": None, "representing_id": None, "event_date": primary_date})

    return raw_records, structured


def _merge_structured(base: dict, llm_data: dict) -> dict:
    merged = dict(base)
    if llm_data.get("source_type") and llm_data["source_type"] != "unknown":
        merged["source_type"] = llm_data["source_type"]
    if llm_data.get("primary_org"):
        merged["primary_org"] = llm_data["primary_org"]
    if llm_data.get("primary_org_nid"):
        merged["primary_org_nid"] = llm_data["primary_org_nid"]

    for field in ("organisations", "people", "relations", "amounts", "dates"):
        seen = {json.dumps(x, sort_keys=True, ensure_ascii=False) for x in merged.get(field, [])}
        for item in llm_data.get(field, []) or []:
            key = json.dumps(item, sort_keys=True, ensure_ascii=False)
            if key not in seen:
                merged[field].append(item)
                seen.add(key)
    return merged


def extract_document(doc_name: str, raw_text: str, mode: str = EXTRACTION_MODE,
                     provider: str = LLM_PROVIDER, model: str = LLM_MODEL) -> dict:
    repaired_text, orientation = detect_and_repair_rtl(raw_text, Path(doc_name).suffix)
    norm_text = normalize_persian(repaired_text)
    raw_records, structured = extract_with_rules(doc_name, norm_text, orientation)

    active_mode = "rules"
    if mode in ("llm", "hybrid"):
        llm_data = extract_with_llm_api(doc_name, norm_text, provider=provider, model=model)
        if llm_data:
            active_mode = mode
            structured = _merge_structured(structured, llm_data) if mode == "hybrid" else {
                "doc_name": doc_name,
                "source_type": llm_data.get("source_type", "unknown"),
                "orientation": orientation,
                "primary_org": llm_data.get("primary_org"),
                "primary_org_nid": llm_data.get("primary_org_nid"),
                "organisations": llm_data.get("organisations", []),
                "people": llm_data.get("people", []),
                "relations": llm_data.get("relations", []),
                "amounts": llm_data.get("amounts", []),
                "dates": llm_data.get("dates", []),
            }
            for o in structured.get("organisations", []):
                add_raw(raw_records, doc_name, "organisation", o["raw_name"], 0, norm_text, {"source": active_mode, "national_id": o.get("national_id")})
            for p in structured.get("people", []):
                add_raw(raw_records, doc_name, "person", p["raw_name"], 0, norm_text, {"source": active_mode, "national_code": p.get("national_code")})

    return {
        "doc": doc_name,
        "source_type": structured["source_type"],
        "orientation": orientation,
        "extraction_mode": active_mode,
        "raw_extractions": raw_records,
        "structured": structured,
    }


def load_existing_json_folder(json_dir: Path) -> list[dict]:
    items = []
    for jp in sorted(json_dir.glob("*.json")):
        payload = json.loads(jp.read_text(encoding="utf-8"))
        doc_name = payload.get("doc", f"{jp.stem}.txt")
        structured = payload.get("structured")
        if not isinstance(structured, dict):
            structured = {
                "doc_name": doc_name,
                "source_type": payload.get("source_type", "unknown"),
                "orientation": payload.get("text_orientation", "normal"),
                "primary_org": payload.get("primary_org"),
                "primary_org_nid": payload.get("primary_org_nid"),
                "organisations": payload.get("organisations", []),
                "people": payload.get("people", []),
                "relations": payload.get("relations", []),
                "amounts": payload.get("amounts", []),
                "dates": payload.get("dates", []),
            }
        items.append({
            "doc": doc_name,
            "status": payload.get("status", "ok_loaded_existing_json"),
            "char_count": payload.get("char_count", 0),
            "notes": payload.get("notes", "Loaded from existing JSON folder"),
            "source_type": structured.get("source_type", "unknown"),
            "orientation": structured.get("orientation", "normal"),
            "raw_extractions": payload.get("extractions", []),
            "structured": structured,
        })
    return items


# ---------------------------------------------------------------------------
# SQLite Schema & Idempotent Entity Resolution
# ---------------------------------------------------------------------------

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS documents (doc_name TEXT PRIMARY KEY, source_type TEXT, status TEXT, text_orientation TEXT, char_count INTEGER, notes TEXT);
CREATE TABLE IF NOT EXISTS organisations (org_id INTEGER PRIMARY KEY AUTOINCREMENT, national_id TEXT UNIQUE, reg_number TEXT, canonical_name TEXT NOT NULL, canonical_key TEXT NOT NULL UNIQUE, ticker TEXT, legal_form TEXT);
CREATE TABLE IF NOT EXISTS organisation_aliases (org_id INTEGER NOT NULL REFERENCES organisations(org_id), raw_name TEXT NOT NULL, doc_name TEXT NOT NULL REFERENCES documents(doc_name), UNIQUE(org_id, raw_name, doc_name));
CREATE TABLE IF NOT EXISTS people (person_id INTEGER PRIMARY KEY AUTOINCREMENT, national_code TEXT UNIQUE, canonical_name TEXT NOT NULL, canonical_key TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS person_aliases (person_id INTEGER NOT NULL REFERENCES people(person_id), raw_name TEXT NOT NULL, doc_name TEXT NOT NULL REFERENCES documents(doc_name), UNIQUE(person_id, raw_name, doc_name));
CREATE TABLE IF NOT EXISTS relations (relation_id INTEGER PRIMARY KEY AUTOINCREMENT, subject_type TEXT NOT NULL, subject_id INTEGER NOT NULL, role TEXT NOT NULL, object_org_id INTEGER NOT NULL REFERENCES organisations(org_id), representing_org_id INTEGER REFERENCES organisations(org_id), event_date TEXT NOT NULL DEFAULT '', doc_name TEXT NOT NULL REFERENCES documents(doc_name));
CREATE UNIQUE INDEX IF NOT EXISTS idx_relations_unique ON relations(subject_type, subject_id, role, object_org_id, COALESCE(representing_org_id, -1), event_date, doc_name);
CREATE TABLE IF NOT EXISTS amounts (amount_id INTEGER PRIMARY KEY AUTOINCREMENT, org_id INTEGER REFERENCES organisations(org_id), amount_raw TEXT NOT NULL, amount_rials INTEGER, unit TEXT, context_label TEXT NOT NULL DEFAULT '', doc_name TEXT NOT NULL REFERENCES documents(doc_name));
CREATE UNIQUE INDEX IF NOT EXISTS idx_amounts_unique ON amounts(COALESCE(org_id, -1), amount_raw, context_label, doc_name);
CREATE TABLE IF NOT EXISTS dates (date_id INTEGER PRIMARY KEY AUTOINCREMENT, doc_name TEXT NOT NULL REFERENCES documents(doc_name), raw_date TEXT NOT NULL, normalized_jalali TEXT NOT NULL, context_label TEXT NOT NULL DEFAULT '', UNIQUE(doc_name, raw_date, context_label));
"""


def upsert_organisation(cur, raw_name, national_id, reg_number, ticker, legal_form, doc_name):
    ckey = canonical_key(raw_name)
    if not ckey or len(ckey) < 2: return None
    row = cur.execute("SELECT org_id, national_id, reg_number, ticker, legal_form FROM organisations WHERE national_id = ?", (national_id,)).fetchone() if national_id else None
    if not row:
        row = cur.execute("SELECT org_id, national_id, reg_number, ticker, legal_form FROM organisations WHERE canonical_key = ?", (ckey,)).fetchone()
    # Conservative token-subset match for abbreviated names without a national_id (e.g., "شرکت یارانه مس" -> "شرکت خدمات بازرگانی یارانه مس")
    if not row and not national_id:
        toks = distinctive_tokens(raw_name)
        if len(toks) >= 2:
            candidates = []
            for cand in cur.execute("SELECT org_id, national_id, reg_number, ticker, legal_form, canonical_name FROM organisations WHERE national_id IS NOT NULL"):
                cand_toks = distinctive_tokens(cand[5])
                if toks.issubset(cand_toks) or cand_toks.issubset(toks):
                    candidates.append(cand[:5])
            if len(candidates) == 1:
                row = candidates[0]

    if row:
        org_id = row[0]
        if national_id and not row[1]: cur.execute("UPDATE organisations SET national_id = ? WHERE org_id = ?", (national_id, org_id))
        if reg_number and not row[2]: cur.execute("UPDATE organisations SET reg_number = ? WHERE org_id = ?", (reg_number, org_id))
        if ticker and not row[3]: cur.execute("UPDATE organisations SET ticker = ? WHERE org_id = ?", (ticker, org_id))
        if legal_form and not row[4]: cur.execute("UPDATE organisations SET legal_form = ? WHERE org_id = ?", (legal_form, org_id))
    else:
        cur.execute("INSERT INTO organisations (national_id, reg_number, canonical_name, canonical_key, ticker, legal_form) VALUES (?, ?, ?, ?, ?, ?)", (national_id, reg_number, clean_org_name(raw_name), ckey, ticker, legal_form))
        org_id = cur.lastrowid
    cur.execute("INSERT OR IGNORE INTO organisation_aliases (org_id, raw_name, doc_name) VALUES (?, ?, ?)", (org_id, raw_name, doc_name))
    return org_id


def upsert_person(cur, raw_name, national_code, doc_name):
    ckey = canonical_key(raw_name)
    if not ckey or len(ckey) < 3: return None
    row = cur.execute("SELECT person_id, national_code FROM people WHERE national_code = ?", (national_code,)).fetchone() if national_code else None
    if not row:
        row = cur.execute("SELECT person_id, national_code FROM people WHERE canonical_key = ?", (ckey,)).fetchone()
    if row:
        person_id = row[0]
        if national_code and not row[1]: cur.execute("UPDATE people SET national_code = ? WHERE person_id = ?", (national_code, person_id))
    else:
        cur.execute("INSERT INTO people (national_code, canonical_name, canonical_key) VALUES (?, ?, ?)", (national_code, clean_person_name(raw_name), ckey))
        person_id = cur.lastrowid
    cur.execute("INSERT OR IGNORE INTO person_aliases (person_id, raw_name, doc_name) VALUES (?, ?, ?)", (person_id, raw_name, doc_name))
    return person_id


def build_sqlite(extracted_docs: list[dict], db_path: Path):
    conn = sqlite3.connect(str(db_path))
    cur = conn.cursor()
    cur.executescript(SCHEMA_SQL)
    for item in extracted_docs:
        st = item["structured"]
        cur.execute("INSERT INTO documents (doc_name, source_type, status, text_orientation, char_count, notes) VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(doc_name) DO UPDATE SET source_type=excluded.source_type, status=excluded.status, text_orientation=excluded.text_orientation, char_count=excluded.char_count, notes=excluded.notes", (item["doc"], st["source_type"], item.get("status", "ok"), st["orientation"], item.get("char_count", 0), item.get("notes", "")))
    for has_id in (True, False):
        for item in extracted_docs:
            for o in item["structured"].get("organisations", []):
                if bool(o.get("national_id")) == has_id:
                    upsert_organisation(cur, o["raw_name"], o.get("national_id"), o.get("reg_number"), o.get("ticker"), o.get("legal_form"), item["doc"])
        for item in extracted_docs:
            for p in item["structured"].get("people", []):
                if bool(p.get("national_code")) == has_id:
                    upsert_person(cur, p["raw_name"], p.get("national_code"), item["doc"])
    for item in extracted_docs:
        doc_name, st = item["doc"], item["structured"]
        primary_org_id = upsert_organisation(cur, st["primary_org"], st.get("primary_org_nid"), None, None, None, doc_name) if st.get("primary_org") else None
        for rel in st.get("relations", []):
            obj_id = upsert_organisation(cur, rel["object_org"], rel.get("object_org_nid"), None, None, None, doc_name)
            if obj_id is None: continue
            rep_id = upsert_organisation(cur, rel["representing_org"], rel.get("representing_id"), None, None, None, doc_name) if rel.get("representing_org") else None
            subj_id = upsert_person(cur, rel["subject_name"], rel.get("subject_code"), doc_name) if rel["subject_type"] == "person" else upsert_organisation(cur, rel["subject_name"], rel.get("subject_code"), None, None, None, doc_name)
            if subj_id is None: continue
            cur.execute("INSERT OR IGNORE INTO relations (subject_type, subject_id, role, object_org_id, representing_org_id, event_date, doc_name) VALUES (?, ?, ?, ?, ?, ?, ?)", (rel["subject_type"], subj_id, rel["role"], obj_id, rep_id, rel.get("event_date") or "", doc_name))
        for amt in st.get("amounts", []):
            cur.execute("INSERT OR IGNORE INTO amounts (org_id, amount_raw, amount_rials, unit, context_label, doc_name) VALUES (?, ?, ?, ?, ?, ?)", (primary_org_id, amt["amount_raw"], amt["amount_rials"], amt["unit"], amt["context_label"], doc_name))
        for dt in st.get("dates", []):
            cur.execute("INSERT OR IGNORE INTO dates (doc_name, raw_date, normalized_jalali, context_label) VALUES (?, ?, ?, ?)", (doc_name, dt["raw_date"], dt["normalized_jalali"], dt["context_label"]))
    conn.commit()
    conn.close()


def main():
    parser = argparse.ArgumentParser(description="Extract Persian corporate entities into JSON + SQLite.")
    parser.add_argument("corpus_dir", help="Path to folder containing corpus documents")
    parser.add_argument("--raw-dir", default="raw_extractions", help="Folder for existing JSON (when --use-existing-json) or generated JSON")
    parser.add_argument("--db", default="entities.db", help="Output SQLite database path")
    parser.add_argument("--mode", choices=["hybrid", "llm", "rules"], default=EXTRACTION_MODE, help="Extraction mode when generating JSON")
    parser.add_argument("--provider", choices=["gemini", "openai"], default=LLM_PROVIDER, help="LLM API provider")
    parser.add_argument("--model", default=LLM_MODEL, help="LLM model name")
    parser.add_argument("--use-existing-json", action="store_true", default=USE_EXISTING_JSON, help="Use existing JSON files in --raw-dir instead of generating JSON")
    args = parser.parse_args()

    raw_dir = Path(args.raw_dir)
    if args.use_existing_json:
        if not raw_dir.is_dir():
            print(f"Error: existing JSON folder not found: {raw_dir}", file=sys.stderr)
            sys.exit(1)
        extracted_docs = load_existing_json_folder(raw_dir)
        build_sqlite(extracted_docs, Path(args.db))
        print(f"Loaded {len(extracted_docs)} existing JSON files from {raw_dir}/ -> {args.db}")
        return

    corpus_path = Path(args.corpus_dir)
    if not corpus_path.is_dir():
        print(f"Error: corpus directory not found: {corpus_path}", file=sys.stderr)
        sys.exit(1)
    raw_dir.mkdir(parents=True, exist_ok=True)
    extracted_docs = []

    for fpath in sorted(p for p in corpus_path.iterdir() if p.is_file() and not p.name.startswith(".")):
        raw_text, status = read_document(fpath)
        if not raw_text.strip():
            result = {
                "doc": fpath.name, "status": status, "char_count": 0,
                "notes": f"Could not extract text ({status})", "source_type": "unprocessed",
                "orientation": "n/a", "extraction_mode": args.mode, "raw_extractions": [],
                "structured": {
                    "doc_name": fpath.name, "source_type": "unprocessed", "orientation": "n/a",
                    "primary_org": None, "primary_org_nid": None,
                    "organisations": [], "people": [], "relations": [], "amounts": [], "dates": [],
                },
            }
        else:
            result = extract_document(fpath.name, raw_text, mode=args.mode, provider=args.provider, model=args.model)
            result["status"], result["char_count"], result["notes"] = status, len(raw_text), ""

        (raw_dir / f"{fpath.stem}.json").write_text(
            json.dumps({
                "doc": result["doc"],
                "status": result["status"],
                "source_type": result["source_type"],
                "text_orientation": result["orientation"],
                "extraction_mode": result.get("extraction_mode", args.mode),
                "extraction_count": len(result["raw_extractions"]),
                "extractions": result["raw_extractions"],
                "structured": result["structured"],
            }, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        extracted_docs.append(result)

    build_sqlite(extracted_docs, Path(args.db))
    print(f"Generated JSONs ({args.mode}) in {raw_dir}/ and built {args.db}")


if __name__ == "__main__":
    main()
