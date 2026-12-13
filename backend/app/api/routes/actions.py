from fastapi import APIRouter, HTTPException, Header
from typing import Optional, Dict, Any
from app.database import db
from app.security import extract_bearer_user_id
from app.schemas.payloads import (
    ActionLineageResponse,
    ActionStatusUpdateRequest
)

router = APIRouter(prefix="/api/actions", tags=["Action Lineage & Lifecycle Ledger"])


def _authorize_actions_ws(x_workspace_id: Optional[str], authorization: Optional[str]) -> str:
    ws_id = x_workspace_id.strip() if isinstance(x_workspace_id, str) and x_workspace_id.strip() else "ws_default"
    if ws_id == "ws_default":
        plan_info = db.get_workspace_plan_and_usage(ws_id)
        if plan_info["plan_tier"] == "free":
            return ws_id
    user_id = extract_bearer_user_id(authorization)
    if not user_id:
        raise HTTPException(status_code=401, detail="Authentication required for this workspace.")
    if not db.user_has_workspace_access(user_id, ws_id):
        raise HTTPException(status_code=403, detail="Access denied to requested workspace.")
    return ws_id


@router.get("/lineage", response_model=ActionLineageResponse)
async def get_action_lineage(
    x_workspace_id: Optional[str] = Header("ws_default"),
    authorization: Optional[str] = Header(None),
):
    """
    Returns the comprehensive cross-meeting transcript of all actions,
    their status (RUNNING, CLOSED, BLOCKED), modification history,
    origin meetings, and predecessor/successor lineage.
    """
    ws_id = _authorize_actions_ws(x_workspace_id, authorization)
    lineage = db.get_action_lineage(workspace_id=ws_id)
    return ActionLineageResponse(**lineage)

@router.post("/{action_id}/status")
async def update_action_status(
    action_id: str,
    payload: ActionStatusUpdateRequest,
    x_workspace_id: Optional[str] = Header("ws_default"),
    authorization: Optional[str] = Header(None),
):
    """
    Updates the operational lifecycle status of an action (RUNNING, CLOSED, BLOCKED),
    and appends a verifiable chronological audit event to the action history trail.
    """
    ws_id = _authorize_actions_ws(x_workspace_id, authorization)
    try:
        res = db.update_action_status(
            action_id=action_id,
            status=payload.status,
            meeting_id=payload.meeting_id,
            note=payload.note,
            workspace_id=ws_id
        )
        return res
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to update action status: {str(e)}")

@router.post("/seed-lineage-journey")
async def seed_action_lineage_journey(
    x_workspace_id: Optional[str] = Header("ws_default"),
    authorization: Optional[str] = Header(None),
):
    """
    Seeds the exact 3-meeting action lifecycle described by the user:
    - Meeting 1 (Oct 12): Alex assigned to "Define database schema" -> Status: RUNNING.
    - Meeting 2 (Oct 19): "Define database schema" modified with new JSONB requirements.
    - Meeting 3 (Oct 26): "Define database schema" completed & CLOSED.
                          Follow-up "Implement database schema" assigned to Bobby -> Status: RUNNING.
    """
    ws_id = _authorize_actions_ws(x_workspace_id, authorization)
    try:
        res = db.seed_action_lineage_demo(workspace_id=ws_id)
        return res
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to seed lineage journey: {str(e)}")

