from fastapi import APIRouter, Header, HTTPException
from typing import Optional
from app.schemas.payloads import WeeklyDigestResponse
from app.services.digest_service import digest_service
from app.security import extract_bearer_user_id
from app.database import db

router = APIRouter(prefix="/api/digests", tags=["Digests & Reminders"])

def _authorize_digest_ws(x_workspace_id: Optional[str], authorization: Optional[str]) -> str:
    ws_id = x_workspace_id.strip() if isinstance(x_workspace_id, str) and x_workspace_id.strip() else "ws_default"
    if ws_id != "ws_default":
        user_id = extract_bearer_user_id(authorization)
        if not user_id:
            raise HTTPException(status_code=401, detail="Authentication required for this workspace.")
        if not db.user_has_workspace_access(user_id, ws_id):
            raise HTTPException(status_code=403, detail="Access denied to requested workspace.")
    return ws_id

@router.get("/weekly", response_model=WeeklyDigestResponse)
async def get_weekly_digest(
    x_workspace_id: Optional[str] = Header("ws_default"),
    authorization: Optional[str] = Header(None),
):
    """
    Returns weekly digest grouped by person for the active workspace.
    """
    ws_id = _authorize_digest_ws(x_workspace_id, authorization)
    return digest_service.generate_weekly_digest(workspace_id=ws_id)

@router.get("/reminders")
async def get_deadline_reminders(
    x_workspace_id: Optional[str] = Header("ws_default"),
    authorization: Optional[str] = Header(None),
):
    """
    Returns all upcoming deadlines tagged with 24h / 48h urgency for the active workspace.
    """
    ws_id = _authorize_digest_ws(x_workspace_id, authorization)
    digest = digest_service.generate_weekly_digest(workspace_id=ws_id)
    all_reminders = []
    for member in digest.members:
        for rem in member.reminders:
            if rem.urgency in ["critical_24h", "upcoming_48h"]:
                all_reminders.append(rem)
    return {"reminders": all_reminders, "count": len(all_reminders)}

