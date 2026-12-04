# Persian Corporate Entity & Network Extraction

Extracts organisations, people, dates, financial amounts, and corporate connections from 20 Persian corporate disclosures and official gazette notices into two layers: an untouched **raw JSON provenance layer** (`raw_extractions/`) and a clean, de-duplicated **SQLite database** (`entities.db`).

## Quick Start

```bash
python run.py corpus/
```

Optional flags:
```bash
python run.py corpus/ --raw-dir raw_extractions --db entities.db
```

- **Dependencies**: Python 3.10+ standard library only for `.txt`, `.docx`, and HTML-based `.xls` files. For binary `.pdf` and BIFF `.xls` files, install `pip install pypdf xlrd` (automatically detected if present).
- **Idempotency**: Running `python run.py corpus/` twice overwrites per-document JSON files deterministically and inserts zero duplicate rows into `entities.db`.

## Database Schema (`entities.db`)

| Table | Purpose |
| :--- | :--- |
| `documents` | Tracks every input file, source type, RTL orientation repair status, and any processing errors (`doc_03.xls`). |
| `organisations` | One de-duplicated row per organisation, keyed on 11-digit `national_id` when available, with fallback to normalized `canonical_key`. |
| `organisation_aliases` | Preserves every raw spelling observed across documents (e.g., `کارگزاری بورس اثل`, `آثل`, and `کارگزاری توسعه معاملات کیان` all link to `10101548510`). |
| `people` | One de-duplicated row per person, keyed on 10-digit `national_code` when available, with fallback to normalized `canonical_key`. |
| `person_aliases` | Preserves every raw spelling of a person's name per document. |
| `relations` | Core "who is connected to whom" edge table: `subject_type`, `subject_id`, `role`, `object_org_id`, optional `representing_org_id`, `event_date`, and `doc_name`. |
| `amounts` | Extracted financial figures (`amount_raw`, integer `amount_rials`, `unit`, `context_label`, `doc_name`). |
| `dates` | Extracted dates (`raw_date`, normalized Jalali `YYYY/MM/DD`, `context_label`, `doc_name`). |

## Example Queries

```bash
sqlite3 entities.db < queries.sql
```
