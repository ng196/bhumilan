# BhuMilan

Land records about the same plot often disagree — the deed says 1 acre, the map says 0.94, and a court case sits unnoticed. BhuMilan reads every document for one parcel and will flag those contradictions.

**This prototype:** upload documents → Sarvam OCR reads them → you see the text.

## Problem

Farmers and officials check land papers one at a time. Conflicts surface years later in court. Nobody reads *all* records for a plot together.

## Solution

1. **Read** — OCR (Sarvam Vision) turns scans/PDFs into text
2. **Join** — match the same plot and people across files *(next)*
3. **Flag** — list exact contradictions with quotes *(next)*

## What's working

- Upload PDF / JPG / PNG
- OCR in Indian languages (Hindi, Kannada, Marathi, Tamil, English, …)
- Simple web page, runs on your laptop

## Tech

Python, FastAPI, one HTML page, [Sarvam Document AI](https://docs.sarvam.ai/api/api-guides-tutorials/document-intelligence/overview)

## Setup

1. Get an API key: [dashboard.sarvam.ai](https://dashboard.sarvam.ai)
2. Copy `.env.example` to `.env` and paste the key as `SARVAM_API_KEY=...`
3. `pip install -r requirements.txt`
4. `python app.py`
5. Open http://127.0.0.1:8000

## Sample documents

Drop files for **one parcel** into `samples/` (sale deed, RTC/pahani, mutation, court order — PDF or image).

Then open the UI, upload those files, pick the document language, and click **Read documents**.

## Layout

```
bhumilan/
  README.md
  app.py              # server + OCR
  requirements.txt
  .env.example        # SARVAM_API_KEY=
  ui/index.html       # the web page
  samples/            # your case documents go here
```

No deploy needed. Laptop only.
