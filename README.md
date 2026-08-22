# BhuMilan

Land records about the same plot often disagree — the deed says 1 acre, the map says 0.94, and a court case sits unnoticed. BhuMilan reads every document for one parcel and flags those contradictions.

## Problem

Farmers and officials check land papers one at a time. Conflicts surface years later in court. Nobody reads *all* records for a plot together.

## Solution

1. **Read** — Sarvam OCR turns scans/PDFs into text
2. **Join** — pull survey no, owner, village, area from that text
3. **Flag** — report where the papers contradict each other

## What's working

- Upload PDF / JPG / PNG (one plot, many files)
- OCR in Indian languages
- Extract survey number, owner, village, area
- Flag `AREA_MISMATCH`, `OWNER_DISAGREEMENT`, `SURVEY_NO_CONFLICT`
- Single web page, laptop only

## Tech

Python, FastAPI, one HTML file, [Sarvam Document AI](https://docs.sarvam.ai/api/api-guides-tutorials/document-intelligence/overview)

## Setup

1. Get a key at [dashboard.sarvam.ai](https://dashboard.sarvam.ai)
2. Copy `.env.example` to `.env` → `SARVAM_API_KEY=...`
3. `pip install -r requirements.txt`
4. `python app.py`
5. Open http://127.0.0.1:8000

## Demo

`samples/` has a planted pair for the same plot:

| File | What it says |
|---|---|
| `test_deed.png` | Survey 224/11 · 1.00 acre · Rama Gowda |
| `test_rtc.png` | Survey 224/11 · 0.94 acre · Rama Gowda |

Upload both (language: English) → should fire **AREA_MISMATCH**.

Swap in your own deed / RTC / mutation / court order for a real case.

## Layout

```
bhumilan/
  README.md
  app.py              # OCR + extract + flags
  requirements.txt
  .env.example
  ui/index.html
  samples/            # case documents
```

No deploy needed.
