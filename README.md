# BhuMilan — Land Record Conflict Detector

Land records about the same plot often contradict each other — the mutation entry says approved on 18th August while the register list says 19th August, or the deed specifies 1.00 acre while the RTC records 0.94 acre. **BhuMilan** reads every document for a single land parcel and automatically flags cross-document contradictions with direct citation evidence and scan inspection.

---

## 🎯 Problem & Pitch

Farmers and revenue officials examine land records in isolation. Contradictions stay hidden for years until litigation erupts in revenue court, causing stalled infrastructure and lost property rights. Nobody reads **all** records for a parcel together.

### The Pipeline: `READ → JOIN → FLAG`
1. **READ** — Indic OCR via **Sarvam Document AI (Sarvam Vision 1.5)** turns degraded portal scans and PDFs into structured text.
2. **JOIN** — Unified Indic regex & gazetteer extractors resolve Survey Number (including bare `1/1` and `1*1`), Extent (standard acres/guntas & Karnataka `1.17.00` format), Mutation IDs (`T1`), and dates.
3. **FLAG** — Deterministic conflict engine computes discrepancies across documents and returns verbatim evidence quotes linking back to the source scan and highlighted OCR text.

---

## 🚀 Live Demo Walkthrough

### 1. Real Karnataka Portal Pack (`demo_pack/`)
Upload the real Karnataka Bhoomi portal screenshots for **Survey 1/1** (Language: **Kannada `kn-IN`**):

| Document | Extracted Value | Role |
|---|---|---|
| `RTC_V11_survey_1x1_p1.png` | Survey 1/1 · Extent 1.17.00 (1 ac 17 gts) | Record of Rights (Pahani) |
| `MR_list_survey_1x1.png` | Mutation T1 · Approval Date **19/08/2022** | Mutation Register Index |
| `MR_T1_2022-23_survey_1x1_top.png` | Mutation T1 · Entry Date **18/08/2022** · Area 1.31.00 | Mutation Order Form |

#### ⚠️ Result:
- **`DATE_MISMATCH` (MEDIUM)**: Fires on Mutation `T1` (`18/08/2022` in Mutation Order vs `19/08/2022` in Register list).
- **`AREA_MISMATCH` (HIGH)**: 1 ac 17 guntas in RTC vs 1 ac 31 guntas in Mutation Order (24.6% discrepancy).
- Click **"🔍 Inspect Contradiction Evidence"** in the UI to view the dual-pane evidence modal with the **Original Scan** and **OCR Text Highlight**.

---

### 2. Planted English Sample Pair (`samples/`)
For quick testing with synthetic deeds:
| File | Extracted Values |
|---|---|
| `test_deed.png` | Survey 224/11 · 1.00 acre · Rama Gowda |
| `test_rtc.png` | Survey 224/11 · 0.94 acre · Rama Gowda |

#### ⚠️ Result:
- Fires **`AREA_MISMATCH` (HIGH)** with 6% discrepancy.

---

## 🗺️ SIH 2026 PS Roadmap (v1 → v5)

| Version | Capability Added | Maps to SIH PS |
|---|---|---|
| **v1 (This Build)** | **Cross-document contradiction detector (READ → JOIN → FLAG)** + Indic OCR + Evidence Overlay | Core Foundation |
| **v2** | Handwriting-grade Indic OCR + Court order seal validation | PS 26018 |
| **v2.5** | Geospatial map-vs-text geometry contradiction engine | PS 26013 |
| **v3** | National Land Stack DPI integration (ULPIN join key) | PS 26014 |
| **v3.5** | Drone survey + GPS field boundary layer verification | PS 26010 + 26012 |
| **v4** | Acquisition lifecycle & land dispute delay-prediction ML | PS 26016 + 26017 |
| **v5** | 3D ULPIN volumetric cadastre | PS 26011 |

---

## 💻 Tech Stack & Architecture

- **Backend**: Python 3.11+, FastAPI, Uvicorn, Pydantic v2
- **OCR Engine**: [Sarvam Document AI](https://docs.sarvam.ai) (`Sarvam Vision 1.5`)
- **Frontend**: Single-page vanilla HTML5, CSS3 GovTech design system, dual-tab Evidence Modal
- **Storage**: User sessions stored in `uploads/{session_id}/`

---

## 🛠️ Quickstart

1. **Clone repository**:
   ```bash
   git clone https://github.com/ng196/bhumilan.git
   cd bhumilan
   ```
2. **Setup environment**:
   ```bash
   pip install -r requirements.txt
   ```
   Ensure `.env` contains your Sarvam API Key:
   ```env
   SARVAM_API_KEY=your_sarvam_api_key_here
   ```
3. **Run Application**:
   ```bash
   python app.py
   ```
4. **Open in Browser**:
   Visit [http://127.0.0.1:8000](http://127.0.0.1:8000) and click **"⚡ Load Real Portal Pack"** or **"⚡ Load Sample Pair"**.
