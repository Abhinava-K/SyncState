from fastapi import FastAPI, Depends, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from typing import Optional
from app.config import settings
from app.api.routes import meetings, staging, digests, settings as settings_route, auth, actions, contact, billing, people
from app.services.extractor_service import extractor_service
from app.services.memory_service import memory_service
from app.services.audit_service import audit_service
from app.database import db
from app.security import require_authenticated_user, extract_bearer_user_id
import uuid

app = FastAPI(
    title=settings.API_TITLE,
    version=settings.API_VERSION,
    description="SyncState: Meeting-to-Execution Agent with Cross-Meeting Conflict Detection and Institutional Memory."
)

# Restrict CORS to explicit allowed origins + multi-device LAN & Render/Vercel previews
allowed_origins = [o.strip() for o in settings.ALLOWED_ORIGINS.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_origin_regex=r"(https://.*\.(onrender\.com|vercel\.app))|(http://(localhost|127\.0\.0\.1|192\.168\.\d+\.\d+|10\.\d+\.\d+\.\d+|172\.(1[6-9]|2\d|3[0-1])\.\d+\.\d+)(:\d+)?)",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include Routers
app.include_router(auth.router)
app.include_router(billing.router)
app.include_router(meetings.router)
app.include_router(staging.router)
app.include_router(actions.router)
app.include_router(digests.router)
app.include_router(settings_route.router)
app.include_router(people.router)
app.include_router(contact.router)

@app.get("/")
async def root():
    return {
        "status": "online",
        "service": "SyncState Agent API",
        "version": settings.API_VERSION,
        "health": "/health",
        "docs": "/docs"
    }

@app.get("/health")
async def health_check():
    return {
        "status": "healthy",
        "service": "SyncState Agent API",
        "integration_mode": settings.INTEGRATION_MODE,
        "database_backend": "mongodb" if settings.MONGO_URI else "sqlite",
        "database": settings.MONGO_DB_NAME if settings.MONGO_URI else settings.DATABASE_PATH,
        "gemini_audio_enabled": bool(settings.GEMINI_API_KEY),
    }

@app.post("/api/reset")
async def reset_database(
    user_id: str = Depends(require_authenticated_user),
    x_workspace_id: Optional[str] = Header("ws_default"),
):
    """
    Clears meetings, decisions, action items, and conflicts strictly for the authenticated user's active workspace.
    """
    ws_id = x_workspace_id or "ws_default"
    if not db.user_has_workspace_access(user_id, ws_id):
        raise HTTPException(status_code=403, detail="Access denied to requested workspace.")
    db.reset_workspace_data(ws_id)
    return {"status": "success", "message": "Workspace records cleared. Clean slate ready!"}

@app.post("/api/seed")
async def seed_demo_data(
    x_workspace_id: Optional[str] = Header("ws_default"),
    authorization: Optional[str] = Header(None),
):
    """
    Seeds Meeting 1 (Architecture & Roadmap Sync) strictly for the caller's active workspace,
    preparing Meeting 2 (Contradictory Sprint Sync) without touching other tenants.
    """
    ws_id = x_workspace_id.strip() if isinstance(x_workspace_id, str) and x_workspace_id.strip() else "ws_default"
    if ws_id != "ws_default" or db.get_workspace_plan_and_usage(ws_id)["plan_tier"] != "free":
        user_id = extract_bearer_user_id(authorization)
        if not user_id:
            raise HTTPException(status_code=401, detail="Authentication required for this workspace.")
        if not db.user_has_workspace_access(user_id, ws_id):
            raise HTTPException(status_code=403, detail="Access denied to requested workspace.")

    # 1. Clear previous database state strictly for this workspace
    db.reset_workspace_data(ws_id)

    # 2. Seed Meeting 1: Architecture Alignment (Oct 12)
    m1_id = f"meet_oct12_arch_{ws_id}" if ws_id != "ws_default" else "meet_oct12_arch"
    m1_turns = [
        {"turn_index": 0, "speaker": "Alex (Tech Lead)", "timestamp": "01:10", "text": "We chose PostgreSQL for our database architecture and we are completely standardizing on it."},
        {"turn_index": 1, "speaker": "Alex (Tech Lead)", "timestamp": "02:30", "text": "Our hard release freeze deadline is set for November 15th to allow two weeks of QA."},
        {"turn_index": 2, "speaker": "Rahul (Backend)", "timestamp": "03:15", "text": "I will finish the Auth and JWT session migration by Thursday."}
    ]
    db.save_meeting(m1_id, "Architecture & Roadmap Alignment", "2026-10-12", m1_turns, workspace_id=ws_id)
    db.upsert_person_profile(ws_id, "Alex (Tech Lead)", domains=["Database Architecture", "Release Timeline"], meeting_id=m1_id)
    db.upsert_person_profile(ws_id, "Rahul (Backend)", domains=["Auth & Security"], meeting_id=m1_id)

    seed_allow_llm = False
    # Decisions for Meeting 1
    d1 = {
        "id": f"dec_arch_postgres_{ws_id}" if ws_id != "ws_default" else "dec_arch_postgres",
        "meeting_id": m1_id,
        "topic": "Database Architecture",
        "statement": "We chose PostgreSQL for our database architecture and are completely standardizing on it.",
        "speaker": "Alex (Tech Lead)",
        "turn_index": 0,
        "verbatim_quote": "We chose PostgreSQL for our database architecture and we are completely standardizing on it.",
        "status": "ACTIVE",
        "embedding": await memory_service.get_embedding("Topic: Database Architecture. Statement: Standardize on PostgreSQL", allow_llm=seed_allow_llm)
    }
    d2 = {
        "id": f"dec_freeze_nov15_{ws_id}" if ws_id != "ws_default" else "dec_freeze_nov15",
        "meeting_id": m1_id,
        "topic": "Release Timeline",
        "statement": "Our hard release freeze deadline is set for November 15th to allow two weeks of QA.",
        "speaker": "Alex (Tech Lead)",
        "turn_index": 1,
        "verbatim_quote": "Our hard release freeze deadline is set for November 15th to allow two weeks of QA.",
        "status": "ACTIVE",
        "embedding": await memory_service.get_embedding("Topic: Release Timeline. Statement: Release freeze deadline set for November 15th", allow_llm=seed_allow_llm)
    }
    db.save_decisions([d1, d2], workspace_id=ws_id)

    # Action Item for Meeting 1
    a1 = {
        "id": f"act_rahul_auth_{ws_id}" if ws_id != "ws_default" else "act_rahul_auth",
        "meeting_id": m1_id,
        "task": "Finish Auth and JWT session migration",
        "assignee": "Rahul",
        "deadline": "Thursday",
        "priority": "high",
        "turn_index": 2,
        "verbatim_quote": "I will finish the Auth and JWT session migration by Thursday.",
        "is_approved": True,
        "external_issue_url": "https://linear.app/syncstate/issue/SYN-101"
    }
    db.save_action_items([a1], workspace_id=ws_id)

    # Mark Meeting 1 as COMMITTED
    db.mark_meeting_status(m1_id, "COMMITTED", workspace_id=ws_id)

    return {
        "status": "success",
        "message": "Demo state seeded with Meeting 1 (Oct 12). Ready to ingest Meeting 2 (Oct 24) to trigger live conflict detection!",
        "seeded_meeting_id": m1_id
    }

def free_port(port: int = 8000):
    """
    On Windows, automatically free port 8000 if an orphaned process or background task
    is holding the socket, preventing [WinError 10013] / [Errno 10048].
    """
    import sys, subprocess, os
    if sys.platform == "win32":
        try:
            current_pid = os.getpid()
            cmd = f'netstat -ano | findstr :{port}'
            out = subprocess.check_output(cmd, shell=True, stderr=subprocess.DEVNULL).decode(errors="ignore")
            for line in out.strip().split("\n"):
                parts = line.strip().split()
                if len(parts) >= 5 and "LISTENING" in parts:
                    pid = int(parts[-1])
                    if pid != current_pid and pid > 0:
                        subprocess.run(f'taskkill /F /T /PID {pid}', shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass

if __name__ == "__main__":
    import uvicorn
    free_port(8000)
    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=True)

