from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel
from typing import Optional
from app.config import settings
from app.database import db
from app.plans import get_plan_limits, has_plan_permission
from app.security import require_authenticated_user
import os

router = APIRouter(prefix="/api/settings", tags=["Settings & Credentials"])


def _resolve_ws(val: Optional[str]) -> str:
    return val.strip() if isinstance(val, str) and val.strip() else "ws_default"


class SettingsResponse(BaseModel):
    gemini_api_key_configured: bool
    gemini_model: str
    github_configured: bool
    github_repo: str
    linear_configured: bool
    integration_mode: str
    plan_tier: str = "free"
    entitlement_role: str = "tier_free"
    allow_live_dispatch: bool = False
    allow_scheduled_digests: bool = False
    digest_webhook_url: Optional[str] = None


class SettingsUpdateRequest(BaseModel):
    github_token: Optional[str] = None
    github_repo: Optional[str] = None
    linear_api_key: Optional[str] = None
    integration_mode: Optional[str] = None
    digest_webhook_url: Optional[str] = None


@router.get("", response_model=SettingsResponse)
async def get_settings(
    user_id: str = Depends(require_authenticated_user),
    x_workspace_id: Optional[str] = Header("ws_default"),
):
    ws_id = _resolve_ws(x_workspace_id)
    if not db.user_has_workspace_access(user_id, ws_id):
        raise HTTPException(status_code=403, detail="Access denied to requested workspace.")

    plan_info = db.get_workspace_plan_and_usage(ws_id)
    limits = get_plan_limits(plan_info["plan_tier"])
    creds = db.get_workspace_credentials(ws_id)
    can_use_gemini = has_plan_permission(limits, "model:gemini_llm") and bool(settings.GEMINI_API_KEY)
    eff_github_token = creds.get("github_token") or settings.GITHUB_TOKEN
    eff_github_repo = creds.get("github_repo") or settings.GITHUB_REPO
    eff_linear_key = creds.get("linear_api_key") or settings.LINEAR_API_KEY
    eff_mode = (creds.get("integration_mode") or settings.INTEGRATION_MODE) if limits.allow_live_dispatch else "mock"

    return SettingsResponse(
        gemini_api_key_configured=can_use_gemini,
        gemini_model=settings.GEMINI_MODEL if can_use_gemini else "local-rule-v1",
        github_configured=bool(eff_github_token),
        github_repo=eff_github_repo,
        linear_configured=bool(eff_linear_key),
        integration_mode=eff_mode,
        plan_tier=limits.tier,
        entitlement_role=limits.role,
        allow_live_dispatch=limits.allow_live_dispatch,
        allow_scheduled_digests=limits.allow_scheduled_digests,
        digest_webhook_url=plan_info.get("digest_webhook_url"),
    )


@router.post("")
async def update_settings(
    payload: SettingsUpdateRequest,
    user_id: str = Depends(require_authenticated_user),
    x_workspace_id: Optional[str] = Header("ws_default"),
):
    ws_id = _resolve_ws(x_workspace_id)
    if not db.user_is_workspace_admin(user_id, ws_id):
        raise HTTPException(status_code=403, detail="Workspace admin role is required to update settings.")

    plan_info = db.get_workspace_plan_and_usage(ws_id)
    limits = get_plan_limits(plan_info["plan_tier"])

    if payload.digest_webhook_url is not None:
        cleaned_hook = payload.digest_webhook_url.strip()
        if cleaned_hook and (not limits.allow_scheduled_digests or not has_plan_permission(limits, "digest:scheduled_webhook")):
            raise HTTPException(
                status_code=403,
                detail="Automated weekly digest webhooks require the Max plan role.",
            )
        db.set_workspace_credentials(ws_id, digest_webhook_url=cleaned_hook)

    if payload.integration_mode is not None:
        mode = payload.integration_mode.strip().lower()
        if mode not in ("mock", "live"):
            raise HTTPException(status_code=400, detail="Integration mode must be 'mock' or 'live'.")
        if mode == "live" and (not limits.allow_live_dispatch or not has_plan_permission(limits, "tracker:live")):
            raise HTTPException(
                status_code=403,
                detail="Live GitHub/Linear dispatch requires an active Pro or Max role.",
            )
        db.set_workspace_credentials(ws_id, integration_mode=mode)

    if payload.github_token is not None:
        if not limits.allow_live_dispatch:
            raise HTTPException(
                status_code=403,
                detail="Tracker API credentials require an active Pro or Max role.",
            )
        db.set_workspace_credentials(ws_id, github_token=payload.github_token.strip())

    if payload.github_repo is not None:
        db.set_workspace_credentials(ws_id, github_repo=payload.github_repo.strip())

    if payload.linear_api_key is not None:
        if not limits.allow_live_dispatch:
            raise HTTPException(
                status_code=403,
                detail="Tracker API credentials require an active Pro or Max role.",
            )
        db.set_workspace_credentials(ws_id, linear_api_key=payload.linear_api_key.strip())

    creds = db.get_workspace_credentials(ws_id)
    eff_mode = (creds.get("integration_mode") or settings.INTEGRATION_MODE) if limits.allow_live_dispatch else "mock"
    eff_github_token = creds.get("github_token") or settings.GITHUB_TOKEN
    can_use_gemini = has_plan_permission(limits, "model:gemini_llm") and bool(settings.GEMINI_API_KEY)
    return {
        "status": "success",
        "message": "Workspace configuration updated successfully.",
        "integration_mode": eff_mode,
        "gemini_active": can_use_gemini,
        "github_active": bool(eff_github_token),
        "plan_tier": limits.tier,
        "entitlement_role": limits.role,
    }
