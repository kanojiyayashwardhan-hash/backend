import json
import os
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent
DATA_FILE = BASE_DIR / "schemes_data.json"
DB_FILE = BASE_DIR / "yojanavaani.db"

app = FastAPI(
    title="YojanaVaani API",
    description="Voice-First Government Scheme Eligibility & Multilingual Q&A Backend",
    version="1.0.0",
)

allowed = os.getenv("ALLOWED_ORIGINS", "*").split(",")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in allowed] if allowed != ["*"] else ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def init_db() -> None:
    conn = sqlite3.connect(DB_FILE)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS field_surveys (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            role TEXT NOT NULL,
            preferred_lang TEXT NOT NULL,
            main_barrier TEXT NOT NULL,
            voice_helpful TEXT NOT NULL,
            notes TEXT
        )
        """
    )
    conn.commit()
    conn.close()


init_db()

with open(DATA_FILE, "r", encoding="utf-8") as f:
    SCHEMES = json.load(f)


class EligibilityRequest(BaseModel):
    age: int = Field(ge=0, le=120, default=20)
    gender: str = Field(default="all")
    state: str = Field(default="Maharashtra")
    occupation: str = Field(default="student")
    income: int = Field(ge=0, default=200000)
    category: str = Field(default="General")


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    lang: str = Field(default="en")


class SurveyEntry(BaseModel):
    role: str
    preferred_lang: str
    main_barrier: str
    voice_helpful: str
    notes: Optional[str] = ""


@app.get("/api/health")
def health_check():
    return {
        "status": "ok",
        "service": "YojanaVaani FastAPI Backend",
        "schemes_loaded": len(SCHEMES),
    }


@app.get("/api/schemes")
def list_schemes(category: Optional[str] = None, q: Optional[str] = None):
    results = SCHEMES
    if category and category.lower() != "all":
        results = [s for s in results if s["category"].lower() == category.lower()]
    if q:
        ql = q.strip().lower()
        results = [
            s
            for s in results
            if ql in json.dumps(s, ensure_ascii=False).lower()
        ]
    return {"count": len(results), "schemes": results}


@app.post("/api/check-eligibility")
def check_eligibility(req: EligibilityRequest):
    matched = []
    for s in SCHEMES:
        if s["stateReq"] != "Any" and s["stateReq"].lower() != req.state.lower():
            continue
        if (
            s["genderReq"] != "all"
            and req.gender != "all"
            and s["genderReq"].lower() != req.gender.lower()
        ):
            continue
        if s.get("seniorUniversalAge") and req.age >= s["seniorUniversalAge"]:
            matched.append(s)
            continue
        if req.age < s["minAge"] or req.age > s["maxAge"]:
            continue
        if req.occupation not in s["occupations"]:
            continue
        if req.category not in s["categories"]:
            continue
        if req.income > s["maxIncome"]:
            continue
        matched.append(s)

    return {"count": len(matched), "profile": req.model_dump(), "schemes": matched}


@app.post("/api/ask")
def ask_assistant(req: AskRequest):
    lang = req.lang if req.lang in ("en", "hi", "mr") else "en"
    q = req.question.lower()
    words = [w.strip(",?.!") for w in q.split() if len(w.strip(",?.!")) >= 2]

    scored = []
    for s in SCHEMES:
        score = 0
        blob = json.dumps(s, ensure_ascii=False).lower()
        for w in words:
            if any(w in kw.lower() or kw.lower() in w for kw in s["keywords"]):
                score += 4
            elif w in blob:
                score += 1
        if score > 0:
            scored.append((score, s))

    scored.sort(key=lambda x: x[0], reverse=True)
    top = [item[1] for item in scored[:3]]

    if not top:
        fallbacks = {
            "en": "No direct match found in our verified scheme database. Try asking about MahaDBT scholarship, Ladki Bahin, Ayushman 70+, Shravan Bal pension, PM-KISAN, or PM Vishwakarma.",
            "hi": "सत्यापित योजना डेटाबेस में सीधा मिलान नहीं मिला। कृपया MahaDBT छात्रवृत्ति, लाडकी बहीण, आयुष्मान 70+, श्रवण बाल पेंशन, PM-KISAN या विश्वकर्मा के बारे में पूछें।",
            "mr": "सत्यापित योजना डेटाबेसमध्ये थेट माहिती सापडली नाही. कृपया MahaDBT शिष्यवृत्ती, लाडकी बहीण, आयुष्मान ७०+, श्रावणबाळ पेन्शन, PM-KISAN किंवा विश्वकर्मा बद्दल विचारा.",
        }
        return {"answer": fallbacks[lang], "matched_schemes": []}

    best = top[0]
    answer = f"{best['title'][lang]}: {best['benefit'][lang]} ({best['eligibility'][lang]})"
    return {"answer": answer, "matched_schemes": top}


@app.get("/api/survey")
def get_surveys():
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT * FROM field_surveys ORDER BY id DESC").fetchall()
    conn.close()
    return {"count": len(rows), "entries": [dict(r) for r in rows]}


@app.post("/api/survey")
def create_survey(entry: SurveyEntry):
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    conn = sqlite3.connect(DB_FILE)
    cur = conn.execute(
        """
        INSERT INTO field_surveys (created_at, role, preferred_lang, main_barrier, voice_helpful, notes)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (now, entry.role, entry.preferred_lang, entry.main_barrier, entry.voice_helpful, entry.notes or ""),
    )
    conn.commit()
    new_id = cur.lastrowid
    conn.close()
    return {"id": new_id, "created_at": now, **entry.model_dump()}
