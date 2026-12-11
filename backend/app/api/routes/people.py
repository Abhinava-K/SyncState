from fastapi import APIRouter, Header, HTTPException
from typing import List, Optional
from app.database import db
from app.security import extract_bearer_user_id
from app.schemas.payloads import PersonProfile, PersonUpsertRequest, PersonUpdateRequest

router = APIRouter(prefix="/api/people", tags=["People & Roles"])


def _resolve_ws(val: Optional[str]) -> str:
    return val.strip() if isinstance(val, str) and val.strip() else "ws_default"


def _authorize_people_ws(ws_id: str, authorization: Optional[str]) -> None:
    if ws_id == "ws_default":
        plan_info = db.get_workspace_plan_and_usage(ws_id)
        if plan_info["plan_tier"] == "free":
            return
    user_id = extract_bearer_user_id(authorization)
    if not user_id:
        raise HTTPException(status_code=401, detail="Authentication required for this workspace.")
    if not db.user_has_workspace_access(user_id, ws_id):
        raise HTTPException(status_code=403, detail="Access denied to requested workspace.")


@router.get("", response_model=List[PersonProfile])
async def list_workspace_people(
    x_workspace_id: Optional[str] = Header("ws_default"),
    authorization: Optional[str] = Header(None),
):
    ws_id = _resolve_ws(x_workspace_id)
    _authorize_people_ws(ws_id, authorization)
    return db.get_workspace_people(ws_id)


@router.post("", response_model=PersonProfile)
async def upsert_workspace_person(
    payload: PersonUpsertRequest,
    x_workspace_id: Optional[str] = Header("ws_default"),
    authorization: Optional[str] = Header(None),
):
    ws_id = _resolve_ws(x_workspace_id)
    _authorize_people_ws(ws_id, authorization)
    created = db.upsert_person_profile(
        workspace_id=ws_id,
        name=payload.name,
        role=payload.role,
        domains=payload.owned_domains,
        authority_level=payload.authority_level,
    )
    if not created:
        raise HTTPException(status_code=400, detail="Valid person name is required (cannot be a generic placeholder).")
    for p in db.get_workspace_people(ws_id):
        if p["id"] == created["id"]:
            return p
    return created


@router.patch("/{person_id}", response_model=PersonProfile)
async def update_workspace_person(
    person_id: str,
    payload: PersonUpdateRequest,
    x_workspace_id: Optional[str] = Header("ws_default"),
    authorization: Optional[str] = Header(None),
):
    ws_id = _resolve_ws(x_workspace_id)
    _authorize_people_ws(ws_id, authorization)
    updated = db.update_person_profile(
        workspace_id=ws_id,
        person_id=person_id,
        role=payload.role,
        owned_domains=payload.owned_domains,
        authority_level=payload.authority_level,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Person profile not found in this workspace.")
    return updated
