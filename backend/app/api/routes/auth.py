from fastapi import APIRouter, HTTPException, Header, Depends, Request
from pydantic import BaseModel
from typing import Optional
from app.api.routes.billing import build_workspace_plan_response
from app.database import db
from app.schemas.payloads import (
    UserRegisterRequest,
    UserLoginRequest,
    AuthResponse,
    UserInfo,
    WorkspaceInfo,
    WorkspacePlanResponse,
    WorkspacePlanUpdateRequest,
)
from app.security import (
    create_access_token,
    extract_bearer_user_id,
    require_authenticated_user,
    check_rate_limit,
    get_client_ip,
)

router = APIRouter(prefix="/api/auth", tags=["Authentication & Multi-Tenancy"])


class ForgotPasswordRequest(BaseModel):
    email: str


@router.post("/register", response_model=AuthResponse)
async def register(payload: UserRegisterRequest, request: Request):
    check_rate_limit(f"register:{get_client_ip(request)}", max_requests=10, window_seconds=60)
    try:
        created = db.create_user(
            email=payload.email,
            name=payload.name,
            password=payload.password,
            org_name=payload.organization_name or "Engineering Org",
        )
        token = create_access_token(created["user"]["id"])
        return AuthResponse(
            access_token=token,
            token_type="bearer",
            user=UserInfo(**created["user"]),
            active_workspace=WorkspaceInfo(**created["active_workspace"]),
            workspaces=[WorkspaceInfo(**w) for w in created["workspaces"]],
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Registration failed: {str(e)}")


@router.post("/login", response_model=AuthResponse)
async def login(payload: UserLoginRequest, request: Request):
    check_rate_limit(f"login:{get_client_ip(request)}", max_requests=15, window_seconds=60)
    user_session = db.verify_user(payload.email, payload.password)
    if not user_session:
        raise HTTPException(status_code=401, detail="Invalid email or password.")

    token = create_access_token(user_session["user"]["id"])
    return AuthResponse(
        access_token=token,
        token_type="bearer",
        user=UserInfo(**user_session["user"]),
        active_workspace=WorkspaceInfo(**user_session["active_workspace"]),
        workspaces=[WorkspaceInfo(**w) for w in user_session["workspaces"]],
    )


@router.get("/me", response_model=AuthResponse)
async def get_current_user_profile(
    user_id: str = Depends(require_authenticated_user),
    x_workspace_id: Optional[str] = Header(None),
):
    """Returns the profile for the verified bearer-authenticated user."""
    session = db.get_user_by_id(user_id)
    if not session:
        raise HTTPException(
            status_code=401,
            detail="Session not found. Please log in again.",
        )

    active_ws = session["active_workspace"]
    if x_workspace_id:
        matching = next((w for w in session["workspaces"] if w["id"] == x_workspace_id), None)
        if not matching:
            raise HTTPException(status_code=403, detail="Access denied to requested workspace.")
        active_ws = matching

    return AuthResponse(
        access_token=create_access_token(user_id),
        token_type="bearer",
        user=UserInfo(**session["user"]),
        active_workspace=WorkspaceInfo(**active_ws),
        workspaces=[WorkspaceInfo(**w) for w in session["workspaces"]],
    )


@router.delete("/me")
async def delete_current_user_account(user_id: str = Depends(require_authenticated_user)):
    """Self-serve account and owned workspace deletion."""
    db.delete_user_account(user_id)
    return {"status": "deleted", "message": "Your account and owned workspace data have been deleted."}


@router.post("/forgot-password")
async def forgot_password(payload: ForgotPasswordRequest, request: Request):
    check_rate_limit(f"forgot:{get_client_ip(request)}", max_requests=5, window_seconds=60)
    if "@" not in payload.email:
        raise HTTPException(status_code=400, detail="Valid email address is required.")
    db.log_password_reset_request(payload.email.strip())
    return {
        "status": "received",
        "message": "If an account exists for that email, a reset request has been logged.",
    }


@router.post("/workspaces", response_model=WorkspaceInfo)
async def create_new_workspace(
    name: str,
    user_id: str = Depends(require_authenticated_user),
):
    try:
        ws = db.create_workspace(name, user_id)
        return WorkspaceInfo(**ws)
    except ValueError as e:
        raise HTTPException(status_code=402, detail=str(e))


def _build_plan_response(ws_id: str) -> WorkspacePlanResponse:
    return build_workspace_plan_response(ws_id)


@router.get("/plan", response_model=WorkspacePlanResponse)
async def get_workspace_plan(
    x_workspace_id: Optional[str] = Header("ws_default"),
    authorization: Optional[str] = Header(None),
):
    ws_id = x_workspace_id.strip() if isinstance(x_workspace_id, str) and x_workspace_id.strip() else "ws_default"
    plan_info = db.get_workspace_plan_and_usage(ws_id)
    if ws_id != "ws_default" or plan_info["plan_tier"] != "free":
        user_id = extract_bearer_user_id(authorization)
        if not user_id or not db.user_has_workspace_access(user_id, ws_id):
            raise HTTPException(status_code=403, detail="Access denied to requested workspace.")
    return _build_plan_response(ws_id)


@router.post("/plan", response_model=WorkspacePlanResponse)
async def update_workspace_plan(
    payload: WorkspacePlanUpdateRequest,
    user_id: str = Depends(require_authenticated_user),
    x_workspace_id: Optional[str] = Header("ws_default"),
):
    """Allow authenticated workspace admins to downgrade to Free; block unpaid self-upgrades."""
    ws_id = x_workspace_id.strip() if isinstance(x_workspace_id, str) and x_workspace_id.strip() else "ws_default"
    if not db.workspace_exists(ws_id) or not db.user_is_workspace_admin(user_id, ws_id):
        raise HTTPException(status_code=403, detail="Workspace admin access is required to manage plan status.")

    if payload.plan_tier != "free":
        raise HTTPException(
            status_code=402,
            detail=(
                "Direct self-upgrade is disabled. Pro and Max roles require verified payment "
                "confirmation via checkout before activation."
            ),
        )

    db.downgrade_workspace_to_free(ws_id, actor=f"user:{user_id}")
    return _build_plan_response(ws_id)
