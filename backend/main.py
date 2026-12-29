import os
import re
import sqlite3
from datetime import datetime
from typing import Optional
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

app = FastAPI(title="UniVoice Grievance Redressal API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "univoice.db")

STATUS_FLOW = ["Open", "Assigned to Dept", "In Progress", "Solved"]

# Demo faculty accounts (change passwords for real deployment)
FACULTY_USERS = {
    "admin": {"password": "admin123", "name": "Central Grievance Admin", "branch": "ALL"},
    "aiml":  {"password": "aiml123",  "name": "Dr. Arvind Kulkarni",     "branch": "AIML"},
    "cse":   {"password": "cse123",   "name": "Prof. Meera Nair",        "branch": "CSE"},
    "ece":   {"password": "ece123",   "name": "Dr. Rajesh Verma",        "branch": "ECE"},
    "eee":   {"password": "eee123",   "name": "Prof. Kavita Rao",        "branch": "EEE"},
    "me":    {"password": "me123",    "name": "Dr. Suresh Patil",        "branch": "ME"},
    "civil": {"password": "civil123", "name": "Prof. Ananya Deshmukh",   "branch": "Civil"},
}

CRITICAL_KEYWORDS = {
    "ragging", "harassment", "abuse", "unsafe", "safety", "fire",
    "short circuit", "electric shock", "emergency", "medical", "threat", "bully"
}


def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS grievances (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticket_no TEXT,
            branch TEXT,
            student_name TEXT,
            usn TEXT,
            email TEXT,
            is_anonymous INTEGER DEFAULT 0,
            category TEXT,
            complaint TEXT,
            language TEXT,
            urgency TEXT,
            status TEXT,
            remarks TEXT DEFAULT '',
            upvotes INTEGER DEFAULT 0,
            updated_at TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ticket_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticket_id INTEGER,
            status TEXT,
            remarks TEXT,
            updated_by TEXT,
            logged_at TEXT,
            FOREIGN KEY (ticket_id) REFERENCES grievances(id)
        )
        """
    )
    conn.commit()
    conn.close()


init_db()


def tokenize(text: str) -> set:
    words = re.findall(r"[a-zA-Z0-9]+", text.lower())
    stop = {"the", "is", "in", "at", "of", "and", "to", "a", "for", "on", "my", "our", "not", "this", "with"}
    return {w for w in words if len(w) > 2 and w not in stop}


def find_similar_open_ticket(conn: sqlite3.Connection, branch: str, text: str):
    new_tokens = tokenize(text)
    if not new_tokens:
        return None
    rows = conn.execute(
        "SELECT id, ticket_no, complaint, upvotes FROM grievances WHERE branch = ? AND status != 'Solved'",
        (branch,),
    ).fetchall()
    best_match = None
    best_score = 0.0
    for row_id, ticket_no, old_text, upvotes in rows:
        old_tokens = tokenize(old_text)
        if not old_tokens:
            continue
        overlap = len(new_tokens & old_tokens)
        union = len(new_tokens | old_tokens)
        score = overlap / union if union else 0.0
        if score >= 0.45 and score > best_score:
            best_score = score
            best_match = {
                "id": row_id,
                "ticket_no": ticket_no,
                "complaint": old_text,
                "upvotes": upvotes,
                "similarity": round(score * 100),
            }
    return best_match


def detect_urgency(text: str, user_urgency: str) -> tuple:
    lower = text.lower()
    if any(kw in lower for kw in CRITICAL_KEYWORDS):
        return "High", True
    return user_urgency, False


class LoginRequest(BaseModel):
    username: str
    password: str


class GrievanceCreate(BaseModel):
    branch: str
    student_name: str
    usn: str
    email: str
    is_anonymous: bool = False
    category: str = "General"
    complaint: str
    language: str = "EN"
    urgency: str = "Medium"


class StatusUpdate(BaseModel):
    status: str
    remarks: Optional[str] = ""
    updated_by: Optional[str] = "Faculty Coordinator"


@app.post("/api/faculty/login")
def faculty_login(req: LoginRequest):
    user = FACULTY_USERS.get(req.username.strip().lower())
    if not user or user["password"] != req.password:
        raise HTTPException(status_code=401, detail="Invalid username or password")
    return {
        "username": req.username.strip().lower(),
        "name": user["name"],
        "branch": user["branch"],
    }


@app.post("/api/grievances/check-duplicate")
def check_duplicate(req: GrievanceCreate):
    conn = sqlite3.connect(DB_PATH)
    match = find_similar_open_ticket(conn, req.branch, req.complaint)
    conn.close()
    return {"duplicate": match}


@app.post("/api/grievances")
def create_grievance(req: GrievanceCreate):
    if not req.complaint.strip():
        raise HTTPException(status_code=400, detail="Complaint cannot be empty")

    final_urgency, auto_escalated = detect_urgency(req.complaint, req.urgency)
    now_str = datetime.now().strftime("%d %b, %I:%M %p")

    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT INTO grievances
        (ticket_no, branch, student_name, usn, email, is_anonymous, category, complaint, language, urgency, status, remarks, upvotes, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "TEMP",
            req.branch,
            req.student_name,
            req.usn,
            req.email,
            1 if req.is_anonymous else 0,
            req.category,
            req.complaint.strip(),
            req.language,
            final_urgency,
            "Open",
            "",
            0,
            now_str,
        ),
    )
    row_id = cursor.lastrowid
    ticket_no = f"UV-{1000 + row_id}"
    cursor.execute("UPDATE grievances SET ticket_no = ? WHERE id = ?", (ticket_no, row_id))

    initial_note = "Ticket submitted by student."
    if auto_escalated:
        initial_note += " Auto-escalated to High urgency (critical keywords detected)."
    cursor.execute(
        "INSERT INTO ticket_logs (ticket_id, status, remarks, updated_by, logged_at) VALUES (?, ?, ?, ?, ?)",
        (row_id, "Open", initial_note, "System", now_str),
    )
    conn.commit()
    conn.close()

    return {
        "id": row_id,
        "ticket_no": ticket_no,
        "status": "Open",
        "urgency": final_urgency,
        "auto_escalated": auto_escalated,
    }


@app.get("/api/grievances")
def get_grievances(branch: Optional[str] = None, mask_anonymous: bool = False):
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    if branch and branch != "ALL":
        rows = conn.execute(
            "SELECT * FROM grievances WHERE branch = ? ORDER BY id DESC", (branch,)
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM grievances ORDER BY id DESC").fetchall()

    results = []
    for row in rows:
        item = dict(row)
        if mask_anonymous and item["is_anonymous"] == 1:
            item["student_name"] = "Anonymous Student"
            item["usn"] = "HIDDEN"
            item["email"] = "hidden@univoiceportal.in"

        logs = conn.execute(
            "SELECT status, remarks, updated_by, logged_at FROM ticket_logs WHERE ticket_id = ? ORDER BY id DESC",
            (item["id"],),
        ).fetchall()
        item["logs"] = [dict(l) for l in logs]
        results.append(item)

    conn.close()
    return results


@app.patch("/api/grievances/{ticket_id}/status")
def update_status(ticket_id: int, req: StatusUpdate):
    if req.status not in STATUS_FLOW:
        raise HTTPException(status_code=400, detail="Invalid status")

    now_str = datetime.now().strftime("%d %b, %I:%M %p")
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        "UPDATE grievances SET status = ?, remarks = ?, updated_at = ? WHERE id = ?",
        (req.status, req.remarks or "", now_str, ticket_id),
    )
    conn.execute(
        "INSERT INTO ticket_logs (ticket_id, status, remarks, updated_by, logged_at) VALUES (?, ?, ?, ?, ?)",
        (ticket_id, req.status, req.remarks or f"Moved to {req.status}", req.updated_by or "Faculty Coordinator", now_str),
    )
    conn.commit()
    conn.close()
    return {"message": f"Updated to {req.status}"}


@app.post("/api/grievances/{ticket_id}/upvote")
def upvote_grievance(ticket_id: int):
    conn = sqlite3.connect(DB_PATH)
    conn.execute("UPDATE grievances SET upvotes = upvotes + 1 WHERE id = ?", (ticket_id,))
    row = conn.execute("SELECT upvotes FROM grievances WHERE id = ?", (ticket_id,)).fetchone()
    conn.commit()
    conn.close()
    return {"upvotes": row[0] if row else 0}