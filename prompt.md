# BHUMILAN — PROJECT PROMPT FOR BUILD AGENT

You are building **BhuMilan v1**, an Indian land-record conflict detector. Read this entire file before writing any code. It contains the product context, exact architecture, plugin contracts, and quality bar.

---

## 1. WHAT THE PRODUCT IS

Farmers' land documents disagree with each other — the deed says 1.00 acre, the map says 0.94, and a court case is pending that nobody noticed. Nobody checks all records together until it's too late (decades in court, lost land, stalled highways).

**BhuMilan lets a user upload multiple documents about ONE parcel of land, reads them all, confirms they describe the same parcel/people, and outputs a conflict report listing exactly where the documents contradict each other — with evidence.**

Pipeline: `READ → JOIN → FLAG` (from the original pitch deck).

- **READ** = OCR layer (plugin) → raw text from scans/PDFs
- **JOIN** = field extraction + entity matching across documents
- **FLAG** = V-layer (plugin) → conflict report

## 2. SCOPE OF THIS BUILD (v1 ONLY)

- ✅ Backend API + web UI + plugin system + conflict rules engine
- ❌ NO synthetic data generation (a teammate handles data collection separately)
- ❌ NO geospatial/drone/LiDAR features (future versions)
- ❌ NO auth/payments/deployment infra — runs on localhost

## 3. VERSION ROADMAP (context — do NOT build these now)

| Ver | Adds | Maps to SIH 2026 PS |
|---|---|---|
| v1 | THIS BUILD | — |
| v2 | Handwriting-grade OCR + validation | 26018 |
| v2.5 | Geospatial map-vs-text comparison | 26013 |
| v3 | National Land Stack DPI integration (ULPIN join key) | 26014 |
| v3.5 | Drone survey + GPS field layer | 26010+26012 |
| v4 | Acquisition lifecycle + delay-prediction ML | 26016+26017 |
| v5 | 3D ULPIN volumetric cadastre | 26011 |

Design so future versions slot in WITHOUT rewriting core code — that is exactly why the three layers below are plugins.

---

## 4. MANDATORY PLUGIN ARCHITECTURE

Three layers are plugins. Each is a Python package under `plugins/` implementing a documented interface, loaded dynamically via config (`config.yaml`). Swapping a plugin must require ZERO changes to core code.

```
bhumilan/
├── config.yaml                  # active plugin selection + settings
├── run.py                       # uvicorn entrypoint
├── core/
│   ├── registry.py              # plugin loader/discovery
│   ├── models.py                # Pydantic schemas (shared contracts)
│   ├── pipeline.py              # orchestrates READ→JOIN→FLAG
│   └── matching.py              # name/similarity matching utilities
├── plugins/
│   ├── ocr/
│   │   ├── base.py              # OCREngine ABC
│   │   ├── tesseract_local.py   # CPU fallback
│   │   ├── qwen_vl.py           # local Qwen2.5-VL-7B via transformers+4bit
│   │   └── gemini_flash.py      # Gemini Flash API
│   ├── extract/
│   │   ├── base.py              # FieldExtractor ABC
│   │   └── regex_v1.py          # rule-based Indic field extractor
│   └── flags/
│       ├── base.py              # FlagEngine ABC (the "V layer")
│       └── rules_v1.py          # deterministic conflict rules
├── api/
│   └── main.py                  # FastAPI app + routes
├── ui/
│   ├── index.html               # single-page upload + report UI (vanilla or Alpine)
│   └── static/
├── uploads/                     # stored docs (gitignored)
├── tests/
└── requirements.txt
```

### 4.1 Plugin interface contracts (Pydantic models in core/models.py)

```python
class Document(BaseModel):
    doc_id: str
    filename: str
    mime: str
    ocr_text: str
    ocr_confidence: float        # 0..1, engine-reported or estimated
    fields: "RecordFields"

class RecordFields(BaseModel):
    owner_names: list[str]
    survey_no: str | None
    village: str | None
    district: str | None
    area_value: float | None     # normalized to sq meters
    area_raw: str | None         # original string e.g. "1 acre 12 guntas"
    transaction_date: date | None
    doc_type: str | None         # deed | mutation | ror | court_order | unknown
    source_lang: str | None      # detected language/script

class Conflict(BaseModel):
    rule_id: str                 # e.g. AREA_MISMATCH
    severity: str                # HIGH | MEDIUM | LOW
    description: str             # human-readable, cites values
    docs_involved: list[str]     # doc_ids
    evidence: list[Evidence]     # spans/quotes linking back to sources

class Evidence(BaseModel):
    doc_id: str
    quote: str                   # exact text span from ocr_text
    char_start: int; char_end: int

class ParcelReport(BaseModel):
    parcel_id: str
    generated_at: datetime
    n_documents: int
    conflicts: list[Conflict]
    confidence: float            # overall = min(ocr confidences)
    needs_human_review: bool     # True if any doc confidence < 0.85
```

### 4.2 OCR plugin (READ)
```python
class OCREngine(ABC):
    name: str
    def extract(self, image_bytes: bytes, mime: str) -> tuple[str, float]: ...
```
Implement THREE backends, selectable via `config.yaml → ocr.engine`:
1. **tesseract_local** — pytesseract + tessdata hin/kan/mar/tam/eng. Default: always works, CPU-only.
2. **qwen_vl** — Qwen/Qwen2.5-VL-7B-Instruct, 4-bit quantized via transformers+bitsandbytes. Prompt it for raw text transcription (NOT interpretation). Lazy-load model on first use.
3. **gemini_flash** — google-genai SDK, model `gemini-2.0-flash` (or latest flash). Reads GEMINI_API_KEY env var. Free tier = ~500 requests/day, fine for demos.

All three MUST return (text, confidence). For engines without native confidence, estimate via character-level heuristics and say so in the docstring.

### 4.3 Extract plugin (JOIN part 1)
```python
class FieldExtractor(ABC):
    def parse(self, ocr_text: str, lang_hint: str | None) -> RecordFields: ...
```
v1 implementation (`regex_v1`): regex + gazetteer rules handling:
- Area units: acre, hectare, gunta (=1089 sq ft, 40 gunta=1 acre), square feet/meters, bigha (flag as ambiguous if found)
- Names: honorific stripping (Shri/Smt/Sri/Mr.), common transliteration variance handled downstream in matching
- Survey numbers: patterns like "Sy.No. 224/11", "Khasra 123", "Survey No.45-A"
- Dates: dd/mm/yyyy, dd-mm-yyyy, dd.mm.yyyy, "19th August 2019"
- Doc-type classification by keyword hits (sale deed, mutation, RTC/Pahani, encumbrance certificate, judgment order)
Return None fields gracefully — never crash on missing data.

### 4.4 Matching utilities (JOIN part 2, core/matching.py — NOT a plugin)
- Name similarity: Jaro-Winkler (rapidfuzz) ≥ 0.85 → same-person candidate; also token-set overlap after honorific removal.
- Transliteration tolerance: normalize via indic-transliteration where feasible; document limitations honestly in README.
- Same-parcel test: survey_no match OR (village + area within 10%) OR owner-name overlap ≥1.

### 4.5 Flags plugin (V layer)
```python
class FlagEngine(ABC):
    def evaluate(self, docs: list[Document]) -> list[Conflict]: ...
```
v1 rules (`rules_v1`) — each rule has stable `rule_id`:
1. `AREA_MISMATCH` (HIGH): same parcel docs differ >5% after unit normalization
2. `OWNER_DISAGREEMENT` (HIGH): parcels match but no owner overlap across doc pairs
3. `CHAIN_GAP` (MEDIUM): transaction dates leave gap >15 years between consecutive deeds naming same parcel
4. `SURVEY_NO_CONFLICT` (MEDIUM): different survey numbers claimed across docs
5. `DATE_INVERSION` (LOW): child doc dated before parent doc (e.g., mutation before sale deed)
6. `LOW_CONFIDENCE_OCR` (LOW): any doc < 0.85 confidence → needs_human_review
Rules fire independently; one pair can trigger multiple.

---

## 5. API CONTRACTS (FastAPI)

```
POST /api/parcels                    → {parcel_id}          # create parcel session
POST /api/parcels/{id}/documents     # multipart, N files    → [Document summaries]
POST /api/parcels/{id}/analyze       # runs JOIN+FLAG        → ParcelReport
GET  /api/parcels/{id}/report        → ParcelReport (cached)
GET  /api/documents/{doc_id}/file    # serves original for evidence viewer
GET  /api/plugins/status             → which engines active + model load state
GET  /api/health                     → liveness
```

CORS open for localhost dev. Errors return structured JSON `{error, detail}`. Long ops (OCR of big PDFs, model cold-start) must stream progress or poll — UI shows per-document status.

## 6. UI (single page, served at /)

- Drag-drop multi-file upload → creates parcel, shows thumbnails/list
- Per-doc status chips: uploaded → OCR running (engine badge) → fields extracted ✓
- "Analyze" button → conflict report cards:
  - Severity color (HIGH red / MEDIUM amber / LOW gray)
  - Rule ID + plain-language description citing actual values ("Deed says 1.00 ac; Map record says 0.94 ac — 6% delta")
  - Clickable evidence → opens source doc panel highlighting the quoted span
- Overall confidence bar + human-review warning banner when triggered
- Engine switcher dropdown (calls config reload endpoint `POST /api/plugins/select`) — demonstrates plugin swappability live during demos
- Clean, serious design (govtech feel). No login. English labels; handle Indic content in data gracefully (UTF-8 everywhere).

## 7. TECH STACK & CONSTRAINTS

- Python 3.11+, FastAPI, uvicorn, pydantic v2, rapidfuzz, pytesseract, Pillow, pdf2image (or PyMuPDF — prefer PyMuPDF, no poppler dependency), python-multipart
- Optional extras isolated in requirements-optional.txt: torch, transformers, bitsandbytes, accelerate (qwen backend); google-genai (gemini backend)
- All user files under uploads/{parcel_id}/ ; never trust filenames; cap upload size 20MB/file
- Tests: pytest covering field extraction edge cases (gunta conversions, honorifics, date formats), each flag rule firing/not-firing, plugin loading. Core logic ≥80% coverage target.
- README.md: setup (with/without GPU), how to add a new plugin (extend the ABC + drop in folder + config line), known limitations.

## 8. QUALITY BAR / ACCEPTANCE

A demo passes when:
1. `python run.py` starts clean on a laptop without GPU (tesseract default path)
2. Upload 3 sample docs (English printed deed + Kannada scan + Hindi RoR) → per-doc status flows correctly
3. Analyze produces a ParcelReport where AREA_MISMATCH fires on planted 1.00 vs 0.94 discrepancy with correct quotes
4. Switching OCR engine via UI dropdown works with zero restarts (except lazy qwen first-load)
5. `needs_human_review=true` appears when any doc's OCR confidence < 0.85
6. Full pytest suite green
7. Adding a dummy fifth OCR plugin following README takes <15 min without touching core (prove in review)

## 9. HONESTY RULES

- Never fabricate OCR output or confidences. If an engine fails, surface the error to UI.
- Confidence <0.85 → human review banner is NON-NEGOTIABLE (product principle from research: real degraded scans collapse even top models).
- Mark every India-specific assumption (unit tables, doc-type keywords) in one constants module so they're auditable.

Build it end-to-end. When done, print a self-review against Section 8 checklist.
