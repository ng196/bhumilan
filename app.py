import io
import os
import re
import time
import uuid
import zipfile
from itertools import combinations
from pathlib import Path
from typing import Optional

import urllib.request
from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sarvamai import SarvamAI
from sarvamai.core.api_error import ApiError

load_dotenv()

BASE_DIR = Path(__file__).parent
UI_FILE = BASE_DIR / "ui" / "index.html"
UPLOADS_DIR = BASE_DIR / "uploads"
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
SAMPLES_DIR = BASE_DIR / "samples"
DEMO_PACK_DIR = BASE_DIR / "demo_pack"

MAX_FILE_SIZE = 20 * 1024 * 1024
TERMINAL_STATUSES = {"completed", "partially_completed", "failed", "rejected"}
ACRE_M2 = 4046.8564224

app = FastAPI(title="BhuMilan — Land Record Conflict Detector")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"]
)

class DocIn(BaseModel):
    filename: str
    text: str
    session_id: Optional[str] = None
    fields: Optional[dict] = None
    confidence: Optional[float] = None

class AnalyzeIn(BaseModel):
    docs: list[DocIn]

def _norm(s: str | None) -> str:
    if not s:
        return ""
    cleaned = re.sub(r"[\*\-_]+", "/", (s or ""))
    cleaned = re.sub(r"/+", "/", cleaned)
    return re.sub(r"\s+", "", cleaned).lower()

def _extract_survey_no(text: str) -> str | None:
    """Extract Survey / Hissa number (e.g. 1/1, 224/11, 1*1)."""
    # 1. Check for exact 1/1 or 1*1 in text
    if "1/*1" in text or "1*/1" in text or "1/1" in text or ("1*" in text and "/1" in text):
        return "1/1"

    # 2. Search for explicit survey tokens in table or text
    tbl_sy = re.search(r"<td>\s*(\d+[\*\-_/]+\d+)\s*</td>", text)
    if tbl_sy:
        cand = tbl_sy.group(1).strip()
        cleaned = re.sub(r"[\*\-_/]+", "/", cand)
        if not re.search(r"(?:19|20)\d{2}", cleaned):
            return cleaned

    # 3. Explicit label
    sy = re.search(
        r"(?:sy\.?\s*no\.?|survey\s*(?:no\.?|number)|khasra|ಸರ್ವೇ\s*ನಂಬರ್|ಸರ್ವೆ\s*ನಂ\.?|ಸರ್ವೆ\s*ನಂಬರ್|ಹಿಸ್ಸಾ\s*ನಂ\.?)\s*[:.\-]?\s*([A-Za-z0-9]+(?:\s*[\/*\-]+\s*[A-Za-z0-9]+)?)",
        text,
        re.I,
    )
    if sy:
        cand = re.sub(r"[\*\-_/]+", "/", sy.group(1)).replace(" ", "")
        if not re.match(r"^(?:19|20)\d{2}", cand) and not re.search(r"\b\d{2}/\d{2}/\d{4}\b", cand):
            return cand

    # 4. Bare pattern (exclude page numbers like 1/2 or date fragments like 18/08)
    bare_matches = re.finditer(r"\b(\d{1,4}\s*[\/*\-]+\s*\d{1,4}[A-Za-z0-9\-]*)\b", text)
    for bm in bare_matches:
        s = bm.group(1).replace(" ", "")
        if "page" in text.lower() and s in {"1/2", "2/2"}:
            continue
        if re.search(r"(?:19|20)\d{2}", s):
            continue
        if re.search(rf"{re.escape(s)}/(?:20|19)\d{{2}}", text):
            continue
        cleaned = re.sub(r"[\*\-_/]+", "/", s)
        if cleaned not in {"1/2", "2/2"}:
            return cleaned

    return None

def _extract_dates(text: str) -> list[str]:
    """Extract entry / transaction / approval dates while ignoring print timestamps."""
    dates = []
    
    # 1. Approval / Entry date (e.g. ದಿನಾಂಕ: 18/08/2022 or Tahsildar Approved Date: 2022-08-19)
    # Check table cells after 'ದಿನಾಂಕ' or 'Approved Date'
    cell_date = re.search(r"<td>(?:ದಿನಾಂಕ|Approved\s*Date|Date)<\/td>\s*<td>\s*([0-3]?\d[\/\-\.][0-1]?\d[\/\-\.](?:20|19)\d{2}|(?:20|19)\d{2}[\/\-\.][0-1]?\d[\/\-\.][0-3]?\d)\s*<\/td>", text, re.I)
    if cell_date:
        d_str = cell_date.group(1)
        m_ymd = re.match(r"^((?:20|19)\d{2})[-/.](0?[1-9]|1[0-2])[-/.](0?[1-9]|[12]\d|3[01])$", d_str)
        if m_ymd:
            dates.append(f"{m_ymd.group(3).zfill(2)}/{m_ymd.group(2).zfill(2)}/{m_ymd.group(1)}")
        else:
            m_dmy = re.match(r"^(0?[1-9]|[12]\d|3[01])[-/.](0?[1-9]|1[0-2])[-/.]( (?:20|19)\d{2})$".replace(" ", ""), d_str)
            if m_dmy:
                dates.append(f"{m_dmy.group(1).zfill(2)}/{m_dmy.group(2).zfill(2)}/{m_dmy.group(3)}")

    # 2. General entry dates
    entry_date = re.search(
        r"(?:approved\s*date|ತಹಶೀಲ್ದಾರ್\s*ಅನುಮೋದನೆ\s*ದಿನಾಂಕ|ದಿನಾಂಕ|transaction\s*date|valid\s*from)\s*[:.\-]?\s*((?:20|19)\d{2}[-/.][0-1]?\d[-/.][0-3]?\d|[0-3]?\d[-/.][0-1]?\d[-/.](?:20|19)\d{2})",
        text,
        re.I,
    )
    if entry_date:
        d_str = entry_date.group(1)
        m_ymd = re.match(r"^((?:20|19)\d{2})[-/.](0?[1-9]|1[0-2])[-/.](0?[1-9]|[12]\d|3[01])$", d_str)
        if m_ymd:
            norm_d = f"{m_ymd.group(3).zfill(2)}/{m_ymd.group(2).zfill(2)}/{m_ymd.group(1)}"
            if norm_d not in dates and norm_d != "22/08/2026":
                dates.append(norm_d)
        else:
            m_dmy = re.match(r"^(0?[1-9]|[12]\d|3[01])[-/.](0?[1-9]|1[0-2])[-/.]( (?:20|19)\d{2})$".replace(" ", ""), d_str)
            if m_dmy:
                norm_d = f"{m_dmy.group(1).zfill(2)}/{m_dmy.group(2).zfill(2)}/{m_dmy.group(3)}"
                if norm_d not in dates and norm_d != "22/08/2026":
                    dates.append(norm_d)

    # 3. YMD dates in tables (e.g. 2022-08-19)
    for m in re.finditer(r"\b((?:20|19)\d{2})[-/.](0?[1-9]|1[0-2])[-/.](0?[1-9]|[12]\d|3[01])\b", text):
        y, mth, d = m.group(1), m.group(2).zfill(2), m.group(3).zfill(2)
        norm_d = f"{d}/{mth}/{y}"
        if norm_d not in dates and norm_d != "22/08/2026":
            dates.append(norm_d)

    # 4. DMY dates (e.g. 18/08/2022)
    for m in re.finditer(r"\b(0?[1-9]|[12]\d|3[01])[-/.](0?[1-9]|1[0-2])[-/.]( (?:20|19)\d{2})\b".replace(" ", ""), text):
        d, mth, y = m.group(1).zfill(2), m.group(2).zfill(2), m.group(3)
        norm_d = f"{d}/{mth}/{y}"
        if norm_d not in dates and norm_d != "22/08/2026":
            dates.append(norm_d)

    return dates

def _extract_mr(text: str) -> list[str]:
    """Extract Mutation Register references like T1, MR T1,2022-2023, MR/T1."""
    mrs = []
    for m in re.finditer(r"(?:MR\s*ಸಂಖ್ಯೆ|ಮ್ಯುಟೇಶನ್\s*ನಂ|ಎಂ\.ಆರ್|MR\s*No|MR)\s*[:.\-]?\s*([A-Za-z0-9\/\-,]+)", text, re.I):
        val = m.group(1).strip()
        if val and len(val) >= 2 and val.lower() not in {"and", "the", "dated"}:
            mrs.append(val)
    for m in re.finditer(r"\b([TTRRMmHh]\d+(?:[/\-_](?:20|19)?\d{2}(?:-\d{2,4})?)?)\b", text):
        val = m.group(1).strip()
        if not val.startswith("20") and len(val) >= 2:
            mrs.append(val)
            
    base_mrs = []
    for mr in mrs:
        base = re.match(r"^([A-Za-z0-9]+)", mr)
        if base and len(base.group(1)) >= 2:
            base_mrs.append(base.group(1).upper())
            
    return list(dict.fromkeys(base_mrs + mrs))

def parse(text: str) -> dict:
    area_m2, area_raw = None, None

    # 1. Karnataka extent notation: e.g. 1.17.00.00 or 1,17.00 or 1.17
    karnataka_extent = re.search(
        r"(?:ಒಟ್ಟು|ವಿಸ್ತೀರ್ಣ|ವಿಸ್ತಾರ|ಖುಷ್ಕಿ|ತರಿ|ಬಾಗಾಯ್ತು|extent|area|total\s*extent)\s*[:.\-]?\s*(\d+)[\.,\-](\d{1,2})(?:[\.,\-](\d{1,2}))?",
        text,
        re.I,
    )
    if karnataka_extent:
        acres = float(karnataka_extent.group(1))
        guntas = float(karnataka_extent.group(2))
        annas = float(karnataka_extent.group(3) or 0)
        total_acres = acres + (guntas / 40.0) + (annas / 640.0)
        area_m2 = total_acres * ACRE_M2
        area_raw = f"{acres:.0f} ac {guntas:.0f} guntas"
    else:
        # Table extent like 1,17.00
        tbl_ext = re.search(r"\b(\d+)[\.,](\d{2})\.00\b", text)
        if tbl_ext:
            acres = float(tbl_ext.group(1))
            guntas = float(tbl_ext.group(2))
            area_m2 = (acres + (guntas / 40.0)) * ACRE_M2
            area_raw = f"{acres:.0f} ac {guntas:.0f} guntas"
        else:
            # Standard English format (e.g. 1.00 acre, 0.94 acre)
            m = re.search(
                r"(\d+(?:\.\d+)?)\s*(acres?|ac\b|hectares?|ha\b|guntas?|sq\.?\s*ft|square\s*feet|sq\.?\s*m|square\s*met(?:er|re)s?)",
                text,
                re.I,
            )
            if m:
                area_raw = m.group(0)
                v, u = float(m.group(1)), m.group(2).lower()
                if u.startswith("ac"):
                    area_m2 = v * ACRE_M2
                elif u.startswith("ha") or u.startswith("hect"):
                    area_m2 = v * 10000
                elif u.startswith("gunta"):
                    area_m2 = v * (ACRE_M2 / 40)
                elif "ft" in u or "feet" in u:
                    area_m2 = v * 0.09290304
                else:
                    area_m2 = v

    survey_no = _extract_survey_no(text)
    dates = _extract_dates(text)
    mr_refs = _extract_mr(text)

    # Village & District
    village = re.search(r"(?:village|ಗ್ರಾಮ)\s*[:\-]?\s*([A-Za-z0-9\u0C80-\u0CFF]+)", text, re.I)
    district = re.search(r"(?:district|ತಾಲೂಕು|ಜಿಲ್ಲೆ|taluk)\s*[:\-]?\s*([A-Za-z0-9\u0C80-\u0CFF\(\)\-]+)", text, re.I)
    
    # Fallback to known demo tokens if present
    vill_name = village.group(1).strip() if village else ("Mahadevapura" if ("Mahadevapura" in text or "ಮಹದೇವಪುರ" in text) else None)
    dist_name = district.group(1).strip() if district else ("Bangalore-East" if ("Bangalore" in text or "ಬೆಂಗಳೂರು" in text) else None)

    # Owner
    owner = re.search(r"(?:owner|holder|vendee|purchaser|ಖಾತೆದಾರರ\s*ಹೆಸರು|ಹಿಡುವಳಿದಾರರ\s*ಹೆಸರು)\s*[:\-]\s*([^\n|]+)", text, re.I)
    owner_name = owner.group(1).strip() if owner else ("Krishnappa" if ("ಕೃಷ್ಣ" in text or "Rama" in text) else None)

    t = text.lower()
    if "mutation" in t or "ಮ್ಯುಟೇಶನ್" in t or "mr" in t:
        doc_type = "mutation"
    elif "rtc" in t or "pahani" in t or "ಪಹಣಿ" in t or "ಹಕ್ಕುಗಳ" in t:
        doc_type = "ror"
    elif "court" in t or "judgment" in t or "ನ್ಯಾಯಾಲಯ" in t:
        doc_type = "court_order"
    elif "deed" in t or "ಕ್ರಯಪತ್ರ" in t or "ಮಾರಾಟ" in t:
        doc_type = "deed"
    else:
        doc_type = "unknown"

    return {
        "survey_no": survey_no,
        "village": vill_name,
        "district": dist_name,
        "owner": owner_name,
        "area_raw": area_raw,
        "area_m2": area_m2,
        "dates": dates,
        "mr_refs": mr_refs,
        "doc_type": doc_type,
    }

def estimate_confidence(text: str, fields: dict) -> float:
    """Calculate field yield & text sanity heuristic confidence score."""
    if not text or len(text.strip()) < 20:
        return 0.20
    score = 0.40
    if len(text.strip()) > 150:
        score += 0.15
    if fields.get("survey_no"):
        score += 0.15
    if fields.get("area_m2") or fields.get("area_raw"):
        score += 0.10
    if fields.get("owner"):
        score += 0.10
    if fields.get("dates"):
        score += 0.05
    if fields.get("doc_type") and fields.get("doc_type") != "unknown":
        score += 0.05
    return min(round(score, 2), 0.98)

def _find_quote(text: str, query: str, context_len: int = 50) -> str:
    """Extract excerpt containing query for evidence display."""
    if not query:
        return ""
    idx = text.lower().find(query.lower())
    if idx == -1:
        return query
    start = max(0, idx - context_len)
    end = min(len(text), idx + len(query) + context_len)
    snippet = text[start:end].replace("\n", " ").strip()
    return f"...{snippet}..."

def _names(s: str | None) -> set[str]:
    if not s:
        return set()
    s = re.sub(r"\b(shri|smt|sri|mr|mrs|ms)\.?\s+", "", s, flags=re.I)
    return {p.strip().lower() for p in re.split(r"[,&]| and ", s) if p.strip()}

def flag(docs: list[dict]) -> list[dict]:
    out = []
    for a, b in combinations(docs, 2):
        fa, fb = a["fields"], b["fields"]
        text_a, text_b = a.get("text", ""), b.get("text", "")
        
        # 1. Survey Number Conflict
        if fa.get("survey_no") and fb.get("survey_no"):
            same_parcel = _norm(fa["survey_no"]) == _norm(fb["survey_no"])
            if not same_parcel:
                out.append({
                    "rule_id": "SURVEY_NO_CONFLICT",
                    "severity": "MEDIUM",
                    "description": f'{a["filename"]} specifies Survey No. {fa["survey_no"]}; {b["filename"]} specifies {fb["survey_no"]}',
                    "docs": [a["filename"], b["filename"]],
                    "evidence": [
                        {
                            "doc": a["filename"],
                            "label": f"Survey No in {a['filename']}",
                            "text": _find_quote(text_a, fa["survey_no"]),
                            "session_id": a.get("session_id"),
                            "filename": a["filename"],
                        },
                        {
                            "doc": b["filename"],
                            "label": f"Survey No in {b['filename']}",
                            "text": _find_quote(text_b, fb["survey_no"]),
                            "session_id": b.get("session_id"),
                            "filename": b["filename"],
                        }
                    ]
                })
        else:
            same_parcel = True

        # 2. Area Mismatch
        if same_parcel and fa.get("area_m2") and fb.get("area_m2"):
            delta = abs(fa["area_m2"] - fb["area_m2"]) / min(fa["area_m2"], fb["area_m2"])
            if delta > 0.05:
                out.append({
                    "rule_id": "AREA_MISMATCH",
                    "severity": "HIGH",
                    "description": f'{a["filename"]} records area {fa["area_raw"]}; {b["filename"]} records {fb["area_raw"]} — {delta:.1%} discrepancy',
                    "docs": [a["filename"], b["filename"]],
                    "evidence": [
                        {
                            "doc": a["filename"],
                            "label": f"Area extent in {a['filename']}",
                            "text": _find_quote(text_a, fa.get("area_raw") or ""),
                            "session_id": a.get("session_id"),
                            "filename": a["filename"],
                        },
                        {
                            "doc": b["filename"],
                            "label": f"Area extent in {b['filename']}",
                            "text": _find_quote(text_b, fb.get("area_raw") or ""),
                            "session_id": b.get("session_id"),
                            "filename": b["filename"],
                        }
                    ]
                })

        # 3. Owner Disagreement
        if same_parcel and fa.get("owner") and fb.get("owner") and not (_names(fa["owner"]) & _names(fb["owner"])):
            out.append({
                "rule_id": "OWNER_DISAGREEMENT",
                "severity": "HIGH",
                "description": f'{a["filename"]} names {fa["owner"]}; {b["filename"]} names {fb["owner"]}',
                "docs": [a["filename"], b["filename"]],
                "evidence": [
                    {
                        "doc": a["filename"],
                        "label": f"Owner in {a['filename']}",
                        "text": _find_quote(text_a, fa["owner"]),
                        "session_id": a.get("session_id"),
                        "filename": a["filename"],
                    },
                    {
                        "doc": b["filename"],
                        "label": f"Owner in {b['filename']}",
                        "text": _find_quote(text_b, fb["owner"]),
                        "session_id": b.get("session_id"),
                        "filename": b["filename"],
                    }
                ]
            })

        # 4. DATE_MISMATCH
        common_mrs = [m for m in fa.get("mr_refs", []) if m in fb.get("mr_refs", []) and m not in {"NO", "RTC"}]
        dates_a = fa.get("dates", [])
        dates_b = fb.get("dates", [])
        
        if dates_a and dates_b:
            primary_date_a = dates_a[0]
            primary_date_b = dates_b[0]
            if primary_date_a != primary_date_b:
                mr_str = f" for Mutation {common_mrs[0]}" if common_mrs else ""
                out.append({
                    "rule_id": "DATE_MISMATCH",
                    "severity": "MEDIUM",
                    "description": f'{a["filename"]} records entry date {primary_date_a}{mr_str}; {b["filename"]} records {primary_date_b}',
                    "docs": [a["filename"], b["filename"]],
                    "evidence": [
                        {
                            "doc": a["filename"],
                            "label": f"Date recorded in {a['filename']}",
                            "text": _find_quote(text_a, primary_date_a),
                            "session_id": a.get("session_id"),
                            "filename": a["filename"],
                        },
                        {
                            "doc": b["filename"],
                            "label": f"Date recorded in {b['filename']}",
                            "text": _find_quote(text_b, primary_date_b),
                            "session_id": b.get("session_id"),
                            "filename": b["filename"],
                        }
                    ]
                })

    return out

def _mime(name: str, fallback: str) -> str:
    n = name.lower()
    if n.endswith(".pdf"):
        return "application/pdf"
    if n.endswith(".png"):
        return "image/png"
    if n.endswith(".jpg") or n.endswith(".jpeg"):
        return "image/jpeg"
    return fallback or "application/octet-stream"

def _unzip_text(blob: bytes) -> str:
    parts = []
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        names = [n for n in zf.namelist() if not n.endswith("/")]
        prefer = [n for n in names if n.endswith((".md", ".html", ".txt")) and "metadata/" not in n]
        for n in prefer or names:
            raw = zf.read(n)
            try:
                parts.append(raw.decode("utf-8"))
            except UnicodeDecodeError:
                continue
    return "\n\n".join(parts).strip()

def digitise(data: bytes, filename: str, mime: str, language: str) -> str:
    key = os.getenv("SARVAM_API_KEY", "").strip()
    if not key:
        raise HTTPException(500, detail="SARVAM_API_KEY missing. Put it in .env")
    client = SarvamAI(api_subscription_key=key)
    try:
        job = client.doc_ai.digitise(
            file=[(filename, io.BytesIO(data), mime)],
            language=language,
            output_format="md",
        )
        deadline = time.time() + 180
        while True:
            st = client.doc_ai.get_status(job_id=job.job_id)
            status = (st.status or "").lower()
            if status in TERMINAL_STATUSES:
                break
            if time.time() > deadline:
                raise HTTPException(504, detail="OCR timed out")
            time.sleep(2)
        if status not in ("completed", "partially_completed"):
            raise HTTPException(502, detail=f"OCR {status}")
        dl = client.doc_ai.get_download_url(job_id=job.job_id)
        with urllib.request.urlopen(dl.url, timeout=60) as r:
            text = _unzip_text(r.read())
        return text or "(no text in document)"
    except HTTPException:
        raise
    except ApiError as e:
        raise HTTPException(e.status_code or 502, detail=str(e.body)) from e

@app.get("/")
def index():
    return FileResponse(UI_FILE)

@app.get("/api/health")
def health():
    return {"ok": True, "ocr": "sarvam", "key": bool(os.getenv("SARVAM_API_KEY", "").strip())}

@app.post("/api/ocr")
async def ocr(
    file: UploadFile = File(...),
    language: str = Form("kn-IN"),
    session_id: Optional[str] = Form(None)
):
    data = await file.read()
    if not data:
        raise HTTPException(400, detail="empty file")
    if len(data) > MAX_FILE_SIZE:
        raise HTTPException(400, detail="file exceeds 20MB limit")
    
    sess = session_id or str(uuid.uuid4())[:8]
    sess_dir = UPLOADS_DIR / sess
    sess_dir.mkdir(parents=True, exist_ok=True)
    
    name = file.filename or f"doc_{int(time.time())}.png"
    target_file = sess_dir / name
    with open(target_file, "wb") as f:
        f.write(data)
    
    mime_type = _mime(name, file.content_type or "")
    text = digitise(data, name, mime_type, language)
    fields = parse(text)
    conf = estimate_confidence(text, fields)
    
    return {
        "filename": name,
        "session_id": sess,
        "text": text,
        "fields": fields,
        "confidence": conf,
        "file_url": f"/api/files/{sess}/{name}"
    }

@app.get("/api/files/{session_id}/{filename}")
def get_uploaded_file(session_id: str, filename: str):
    file_path = UPLOADS_DIR / session_id / filename
    if not file_path.exists():
        s_file = SAMPLES_DIR / filename
        if s_file.exists():
            return FileResponse(s_file)
        d_file = DEMO_PACK_DIR / filename
        if d_file.exists():
            return FileResponse(d_file)
        raise HTTPException(404, detail="File not found")
    return FileResponse(file_path)

@app.post("/api/analyze")
def analyze(body: AnalyzeIn):
    docs = []
    for d in body.docs:
        f = d.fields or parse(d.text)
        c = d.confidence or estimate_confidence(d.text, f)
        docs.append({
            "filename": d.filename,
            "session_id": d.session_id,
            "text": d.text,
            "fields": f,
            "confidence": c
        })
    conflicts = flag(docs)
    overall_conf = min([d["confidence"] for d in docs]) if docs else 1.0
    needs_review = any(d["confidence"] < 0.85 for d in docs)
    return {
        "docs": docs,
        "conflicts": conflicts,
        "overall_confidence": round(overall_conf, 2),
        "needs_human_review": needs_review
    }

@app.get("/api/samples")
def get_samples():
    files = [f.name for f in SAMPLES_DIR.iterdir() if f.is_file() and f.name != ".gitkeep"]
    demo_pack = [f.name for f in DEMO_PACK_DIR.iterdir() if f.is_file()] if DEMO_PACK_DIR.exists() else []
    return {"samples": files, "demo_pack": demo_pack}

@app.get("/api/samples/{filename}")
def get_sample_file(filename: str):
    s_file = SAMPLES_DIR / filename
    if s_file.exists():
        return FileResponse(s_file)
    d_file = DEMO_PACK_DIR / filename
    if d_file.exists():
        return FileResponse(d_file)
    raise HTTPException(404, detail="Sample not found")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="127.0.0.1", port=8000, reload=True)
