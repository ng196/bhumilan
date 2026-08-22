import io
import os
import time
import zipfile
from pathlib import Path

import urllib.request
from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from sarvamai import SarvamAI
from sarvamai.core.api_error import ApiError

load_dotenv()

UI = Path(__file__).parent / "ui" / "index.html"
MAX = 20 * 1024 * 1024
TERMINAL = {"completed", "partially_completed", "failed", "rejected"}

app = FastAPI(title="BhuMilan")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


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
    return {"filename": name, "text": text}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app:app", host="127.0.0.1", port=8000, reload=True)
