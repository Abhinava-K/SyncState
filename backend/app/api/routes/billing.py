from datetime import datetime, timedelta
import json
from typing import Optional
from fastapi import APIRouter, Depends, Header, HTTPException, Request
import httpx

from app.config import settings
from app.database import db
from app.plans import get_plan_limits
from app.schemas.payloads import (
    AdminEntitlementGrantRequest,
    CheckoutSessionRequest,
    CheckoutVerifyRequest,
    WorkspacePlanResponse,
)
from app.security import (
    require_authenticated_user,
    verify_billing_admin_key,
    verify_stripe_webhook_signature,
)

router = APIRouter(prefix="/api/billing", tags=["Billing & Role Entitlements"])


def build_workspace_plan_response(ws_id: str) -> WorkspacePlanResponse:
    usage = db.get_workspace_plan_and_usage(ws_id)
    limits = get_plan_limits(usage["plan_tier"])
    checkout_ready = bool(
        settings.STRIPE_SECRET_KEY
        and (settings.STRIPE_PRICE_ID_PRO or settings.STRIPE_PRICE_ID_MAX)
    )
    return WorkspacePlanResponse(
        workspace_id=ws_id,
        plan_tier=limits.tier,
        entitlement_role=limits.role,
        display_name=limits.display_name,
        price_monthly_usd=limits.price_monthly_usd,
        permissions=list(limits.permissions),
        entitlement_status=usage.get("entitlement_status", "free"),
        billing_provider=usage.get("billing_provider"),
        expires_at=usage.get("expires_at"),
        self_upgrade_allowed=False,
        checkout_configured=checkout_ready,
        allow_gemini_audio=limits.allow_gemini_audio,
        allow_gemini_llm=limits.allow_gemini_llm,
        allow_live_dispatch=limits.allow_live_dispatch,
        allow_scheduled_digests=limits.allow_scheduled_digests,
        max_voiceprint_profiles=limits.max_voiceprint_profiles,
        voiceprints_used=int(usage.get("voiceprints_used") or 0),
        max_audio_minutes_per_month=limits.max_audio_minutes_per_month,
        audio_minutes_used_this_month=float(usage.get("audio_minutes_used_this_month") or 0.0),
        max_single_audio_seconds=limits.max_single_audio_seconds,
        meetings_this_month=int(usage.get("meetings_this_month") or 0),
        digest_webhook_url=usage.get("digest_webhook_url"),
    )


def _price_id_for_tier(tier: str) -> Optional[str]:
    if tier == "pro":
        return settings.STRIPE_PRICE_ID_PRO
    if tier == "max":
        return settings.STRIPE_PRICE_ID_MAX
    return None


@router.post("/checkout")
async def create_checkout_session(
    payload: CheckoutSessionRequest,
    user_id: str = Depends(require_authenticated_user),
    x_workspace_id: Optional[str] = Header("ws_default"),
):
    ws_id = x_workspace_id.strip() if isinstance(x_workspace_id, str) and x_workspace_id.strip() else "ws_default"
    if not db.workspace_exists(ws_id) or not db.user_is_workspace_admin(user_id, ws_id):
        raise HTTPException(
            status_code=403,
            detail="Workspace admin access is required to initiate billing checkout.",
        )

    price_id = _price_id_for_tier(payload.plan_tier)
    if not settings.STRIPE_SECRET_KEY or not price_id:
        raise HTTPException(
            status_code=503,
            detail=(
                "Verified payment checkout is not enabled on this server yet. "
                "Paid roles can only be activated after Stripe payment confirmation or an authorized platform grant."
            ),
        )

    base_url = settings.FRONTEND_APP_URL.rstrip("/")
    form = {
        "mode": "subscription",
        "line_items[0][price]": price_id,
        "line_items[0][quantity]": "1",
        "client_reference_id": ws_id,
        "metadata[workspace_id]": ws_id,
        "metadata[user_id]": user_id,
        "metadata[plan_tier]": payload.plan_tier,
        "success_url": f"{base_url}/app?checkout=success&session_id={{CHECKOUT_SESSION_ID}}",
        "cancel_url": f"{base_url}/app?checkout=cancelled",
    }
    async with httpx.AsyncClient(timeout=15.0) as client:
        res = await client.post(
            "https://api.stripe.com/v1/checkout/sessions",
            data=form,
            headers={"Authorization": f"Bearer {settings.STRIPE_SECRET_KEY}"},
        )
    if res.status_code >= 400:
        raise HTTPException(status_code=502, detail="Unable to create payment checkout session.")
    session = res.json()
    return {"checkout_url": session.get("url"), "session_id": session.get("id")}


@router.post("/checkout/verify", response_model=WorkspacePlanResponse)
async def verify_checkout_session(
    payload: CheckoutVerifyRequest,
    user_id: str = Depends(require_authenticated_user),
    x_workspace_id: Optional[str] = Header("ws_default"),
):
    ws_id = x_workspace_id.strip() if isinstance(x_workspace_id, str) and x_workspace_id.strip() else "ws_default"
    if not db.workspace_exists(ws_id) or not db.user_is_workspace_admin(user_id, ws_id):
        raise HTTPException(status_code=403, detail="Workspace admin access is required.")
    if not settings.STRIPE_SECRET_KEY:
        raise HTTPException(status_code=503, detail="Billing verification is not configured on this server.")

    async with httpx.AsyncClient(timeout=15.0) as client:
        res = await client.get(
            f"https://api.stripe.com/v1/checkout/sessions/{payload.session_id}",
            headers={"Authorization": f"Bearer {settings.STRIPE_SECRET_KEY}"},
        )
    if res.status_code != 200:
        raise HTTPException(status_code=402, detail="Could not verify payment session.")

    session = res.json()
    meta = session.get("metadata") or {}
    if session.get("payment_status") != "paid":
        raise HTTPException(status_code=402, detail="Payment has not been completed for this session.")
    if meta.get("workspace_id") != ws_id or meta.get("user_id") != user_id:
        raise HTTPException(status_code=403, detail="Checkout session does not belong to this user and workspace.")
    granted_tier = (meta.get("plan_tier") or "").lower()
    if granted_tier not in ("pro", "max"):
        raise HTTPException(status_code=400, detail="Checkout session does not contain a valid paid tier.")

    exp_iso = (datetime.utcnow() + timedelta(days=32)).isoformat()
    db.grant_workspace_entitlement(
        workspace_id=ws_id,
        plan_tier=granted_tier,
        actor=f"stripe_verify:{user_id}",
        billing_provider="stripe",
        subscription_id=str(session.get("subscription") or payload.session_id),
        expires_at=exp_iso,
        event_id=f"stripe_cs_{payload.session_id}",
        metadata={"payment_status": session.get("payment_status")},
    )
    return build_workspace_plan_response(ws_id)


@router.post("/webhook")
async def stripe_billing_webhook(
    request: Request,
    stripe_signature: Optional[str] = Header(None, alias="Stripe-Signature"),
):
    raw_body = await request.body()
    if not verify_stripe_webhook_signature(raw_body, stripe_signature, settings.STRIPE_WEBHOOK_SECRET):
        raise HTTPException(status_code=401, detail="Invalid or missing webhook signature.")

    try:
        event = json.loads(raw_body.decode("utf-8"))
    except Exception:
        raise HTTPException(status_code=400, detail="Malformed webhook JSON payload.")

    event_id = str(event.get("id") or "")
    event_type = str(event.get("type") or "")
    obj = (event.get("data") or {}).get("object") or {}
    meta = obj.get("metadata") or {}
    ws_id = str(meta.get("workspace_id") or obj.get("client_reference_id") or "").strip()

    if not event_id or not ws_id or not db.workspace_exists(ws_id):
        return {"status": "ignored", "reason": "No matching workspace"}

    if event_type in ("checkout.session.completed", "customer.subscription.created", "customer.subscription.updated"):
        if event_type == "checkout.session.completed" and obj.get("payment_status") != "paid":
            return {"status": "ignored", "reason": "Unpaid session"}
        sub_status = str(obj.get("status") or "active").lower()
        if sub_status in ("canceled", "unpaid", "incomplete_expired"):
            db.downgrade_workspace_to_free(ws_id, actor="stripe_webhook", reason=f"{event_type}:{sub_status}")
            return {"status": "processed", "plan_tier": "free"}

        granted_tier = str(meta.get("plan_tier") or "").lower()
        if granted_tier not in ("pro", "max"):
            return {"status": "ignored", "reason": "Missing valid tier metadata"}
        exp_iso = (datetime.utcnow() + timedelta(days=32)).isoformat()
        sub_id = str(obj.get("subscription") or obj.get("id") or "")
        result = db.grant_workspace_entitlement(
            workspace_id=ws_id,
            plan_tier=granted_tier,
            actor="stripe_webhook",
            billing_provider="stripe",
            subscription_id=sub_id,
            expires_at=exp_iso,
            event_id=event_id,
            metadata={"event_type": event_type},
        )
        return {"status": "already_processed" if result.get("duplicate") else "processed", "plan_tier": granted_tier}

    if event_type == "customer.subscription.deleted":
        result = db.grant_workspace_entitlement(
            workspace_id=ws_id,
            plan_tier="free",
            actor="stripe_webhook",
            billing_provider="free",
            subscription_id="",
            expires_at="",
            event_id=event_id,
            metadata={"event_type": event_type},
        )
        return {"status": "already_processed" if result.get("duplicate") else "processed", "plan_tier": "free"}

    return {"status": "ignored", "reason": f"Unhandled event type {event_type}"}


@router.post("/admin/grant", response_model=WorkspacePlanResponse)
async def admin_grant_workspace_role(
    payload: AdminEntitlementGrantRequest,
    x_billing_admin_key: Optional[str] = Header(None, alias="X-Billing-Admin-Key"),
):
    """Fail-closed operator endpoint for authorized paid-tier role provisioning."""
    if not verify_billing_admin_key(x_billing_admin_key):
        raise HTTPException(
            status_code=403,
            detail="Valid platform billing admin credentials are required.",
        )
    if not db.workspace_exists(payload.workspace_id):
        raise HTTPException(status_code=404, detail="Target workspace not found.")

    exp_iso = ""
    if payload.plan_tier != "free" and payload.expires_days:
        exp_iso = (datetime.utcnow() + timedelta(days=payload.expires_days)).isoformat()

    db.grant_workspace_entitlement(
        workspace_id=payload.workspace_id,
        plan_tier=payload.plan_tier,
        actor="platform_billing_admin",
        billing_provider="admin_grant" if payload.plan_tier != "free" else "free",
        subscription_id=f"adm_{payload.workspace_id}" if payload.plan_tier != "free" else "",
        expires_at=exp_iso,
        metadata={"reason": payload.reason or "admin_grant"},
    )
    return build_workspace_plan_response(payload.workspace_id)
