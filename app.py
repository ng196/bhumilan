import io
import os
import re
import time
import zipfile
from itertools import combinations
from pathlib import Path

import urllib.request
from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sarvamai import SarvamAI
from sarvamai.core.api_error import ApiError

load_dotenv()

UI = Path(__file__).parent / "ui" / "index.html"
MAX = 20 * 1024 * 1024
TERMINAL = {"completed", "partially_completed", "failed", "rejected"}

ACRE_M2 = 4046.8564224

app = FastAPI(title="BhuMilan")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


class DocIn(BaseModel):
    filename: str
    text: str


class AnalyzeIn(BaseModel):
    docs: list[DocIn]


def _norm(s: str | None) -> str:
    return re.sub(r"\s+", "", (s or "")).lower()


def parse(text: str) -> dict:
    area_m2, area_raw = None, None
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
    sy = re.search(r"(?:sy\.?\s*no\.?|survey\s*(?:no\.?|number)|khasra)\s*[:.\-]?\s*([A-Za-z0-9]+(?:\s*/\s*[A-Za-z0-9]+)?)", text, re.I)
    village = re.search(r"village\s*[:\-]\s*([^\n|]+)", text, re.I)
    district = re.search(r"district\s*[:\-]\s*([^\n|]+)", text, re.I)
    owner = re.search(r"(?:owner|holder|vendee|purchaser)\s*[:\-]\s*([^\n|]+)", text, re.I)
    t = text.lower()
    if "mutation" in t:
        doc_type = "mutation"
    elif "rtc" in t or "pahani" in t:
        doc_type = "ror"
    elif "court" in t or "judgment" in t:
        doc_type = "court_order"
    elif "deed" in t:
        doc_type = "deed"
    else:
        doc_type = "unknown"
    return {
        "survey_no": sy.group(1).replace(" ", "") if sy else None,
        "village": village.group(1).strip() if village else None,
        "district": district.group(1).strip() if district else None,
        "owner": owner.group(1).strip() if owner else None,
        "area_raw": area_raw,
        "area_m2": area_m2,
        "doc_type": doc_type,
    }


def _names(s: str | None) -> set[str]:
    if not s:
        return set()
    s = re.sub(r"\b(shri|smt|sri|mr|mrs|ms)\.?\s+", "", s, flags=re.I)
    return {p.strip().lower() for p in re.split(r"[,&]| and ", s) if p.strip()}


def flag(docs: list[dict]) -> list[dict]:
    out = []
    for a, b in combinations(docs, 2):
        fa, fb = a["fields"], b["fields"]
        same = bool(fa["survey_no"] and fb["survey_no"] and _norm(fa["survey_no"]) == _norm(fb["survey_no"]))
        if fa["survey_no"] and fb["survey_no"] and _norm(fa["survey_no"]) != _norm(fb["survey_no"]):
            out.append({
                "rule_id": "SURVEY_NO_CONFLICT",
                "severity": "MEDIUM",
                "description": f'{a["filename"]} has {fa["survey_no"]}; {b["filename"]} has {fb["survey_no"]}',
                "docs": [a["filename"], b["filename"]],
            })
        if same and fa["area_m2"] and fb["area_m2"]:
            delta = abs(fa["area_m2"] - fb["area_m2"]) / min(fa["area_m2"], fb["area_m2"])
            if delta > 0.05:
                out.append({
                    "rule_id": "AREA_MISMATCH",
                    "severity": "HIGH",
                    "description": f'{a["filename"]} says {fa["area_raw"]}; {b["filename"]} says {fb["area_raw"]} - {delta:.0%} apart',
                    "docs": [a["filename"], b["filename"]],
                })
        if same and fa["owner"] and fb["owner"] and not (_names(fa["owner"]) & _names(fb["owner"])):
            out.append({
                "rule_id": "OWNER_DISAGREEMENT",
                "severity": "HIGH",
                "description": f'{a["filename"]} names {fa["owner"]}; {b["filename"]} names {fb["owner"]}',
                "docs": [a["filename"], b["filename"]],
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
            if status in TERMINAL:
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
    return FileResponse(UI)


@app.get("/api/health")
def health():
    return {"ok": True, "ocr": "sarvam", "key": bool(os.getenv("SARVAM_API_KEY", "").strip())}


@app.post("/api/ocr")
async def ocr(file: UploadFile = File(...), language: str = Form("en-IN")):
    data = await file.read()
    if not data:
        raise HTTPException(400, detail="empty file")
    if len(data) > MAX:
        raise HTTPException(400, detail="file over 20MB")
    name = file.filename or "document"
    text = digitise(data, name, _mime(name, file.content_type or ""), language)
    return {"filename": name, "text": text, "fields": parse(text)}


@app.post("/api/analyze")
def analyze(body: AnalyzeIn):
    docs = [{"filename": d.filename, "text": d.text, "fields": parse(d.text)} for d in body.docs]
    return {"docs": docs, "conflicts": flag(docs)}


@app.get("/api/samples")
def get_samples():
    s_dir = Path(__file__).parent / "samples"
    files = [f.name for f in s_dir.iterdir() if f.is_file() and f.name != ".gitkeep"]
    return {"samples": files}


@app.get("/api/samples/{filename}")
def get_sample_file(filename: str):
    s_file = Path(__file__).parent / "samples" / filename
    if not s_file.exists():
        raise HTTPException(404, detail="Sample not found")
    return FileResponse(s_file)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app:app", host="127.0.0.1", port=8000, reload=True)
