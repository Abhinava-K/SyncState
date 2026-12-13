import base64
import hashlib
import hmac
import json
import time
from collections import defaultdict, deque
from typing import Deque, Dict, Optional
from fastapi import Header, HTTPException, Request
from app.config import settings

# Sliding-window in-memory rate limiter store: key -> timestamps
_RATE_LIMIT_BUCKETS: Dict[str, Deque[float]] = defaultdict(deque)


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def create_access_token(user_id: str, expires_in_seconds: int = 86400 * 30) -> str:
    """Create an HMAC-SHA256 signed bearer token with an expiration timestamp."""
    payload = {
        "sub": user_id,
        "iat": int(time.time()),
        "exp": int(time.time()) + expires_in_seconds,
    }
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = hmac.new(
        settings.AUTH_SECRET.encode("utf-8"),
        payload_b64.encode("ascii"),
        hashlib.sha256,
    ).digest()
    return f"{payload_b64}.{_b64url_encode(sig)}"


def verify_access_token(token: str) -> Optional[str]:
    """Verify HMAC-SHA256 token signature and expiration; return user_id or None."""
    try:
        parts = token.split(".")
        if len(parts) != 2:
            return None
        payload_b64, sig_b64 = parts
        expected_sig = hmac.new(
            settings.AUTH_SECRET.encode("utf-8"),
            payload_b64.encode("ascii"),
            hashlib.sha256,
        ).digest()
        provided_sig = _b64url_decode(sig_b64)
        if not hmac.compare_digest(expected_sig, provided_sig):
            return None
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        sub = payload.get("sub")
        return str(sub) if sub else None
    except Exception:
        return None


def extract_bearer_user_id(authorization: Optional[str]) -> Optional[str]:
    if not authorization or not isinstance(authorization, str):
        return None
    parts = authorization.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    return verify_access_token(parts[1].strip())


def require_authenticated_user(authorization: Optional[str] = Header(None)) -> str:
    """FastAPI dependency that enforces a valid signed Bearer token."""
    user_id = extract_bearer_user_id(authorization)
    if not user_id:
        raise HTTPException(
            status_code=401,
            detail="Authentication required. Please sign in again.",
        )
    return user_id


def check_rate_limit(key: str, max_requests: int = 20, window_seconds: int = 60) -> None:
    """Enforce sliding-window rate limit with bounded bucket cleanup; raises 429 when exceeded."""
    now = time.time()
    cutoff = now - window_seconds

    # Periodically prune stale buckets so long-running processes stay memory-bounded
    if len(_RATE_LIMIT_BUCKETS) > 1024:
        stale_keys = [k for k, q in _RATE_LIMIT_BUCKETS.items() if not q or q[-1] < cutoff]
        for sk in stale_keys:
            _RATE_LIMIT_BUCKETS.pop(sk, None)

    bucket = _RATE_LIMIT_BUCKETS[key]
    while bucket and bucket[0] < cutoff:
        bucket.popleft()
    if len(bucket) >= max_requests:
        raise HTTPException(
            status_code=429,
            detail="Too many requests. Please wait a moment and try again.",
        )
    bucket.append(now)


def get_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def sign_workspace_entitlement(
    workspace_id: str,
    plan_tier: str,
    entitlement_role: str,
    subscription_id: str = "",
    expires_at: str = "",
) -> str:
    """Compute an HMAC-SHA256 integrity tag binding a workspace to its paid role."""
    canonical = f"{workspace_id}|{plan_tier}|{entitlement_role}|{subscription_id}|{expires_at}"
    return hmac.new(
        settings.AUTH_SECRET.encode("utf-8"),
        canonical.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def verify_workspace_entitlement_sig(
    workspace_id: str,
    plan_tier: str,
    entitlement_role: str,
    subscription_id: str,
    expires_at: str,
    signature: str,
) -> bool:
    if not signature:
        return False
    expected = sign_workspace_entitlement(
        workspace_id=workspace_id,
        plan_tier=plan_tier,
        entitlement_role=entitlement_role,
        subscription_id=subscription_id or "",
        expires_at=expires_at or "",
    )
    return hmac.compare_digest(expected, signature)


def verify_billing_admin_key(provided_key: Optional[str]) -> bool:
    """Fail-closed constant-time verification for privileged billing provisioning."""
    configured = settings.BILLING_ADMIN_SECRET or ""
    if len(configured) < 24 or not provided_key:
        return False
    return hmac.compare_digest(configured, provided_key.strip())


def verify_stripe_webhook_signature(
    payload_bytes: bytes,
    sig_header: Optional[str],
    webhook_secret: Optional[str],
    tolerance_sec: int = 300,
) -> bool:
    """Verify Stripe-Signature t=...,v1=... HMAC with replay window enforcement."""
    if not webhook_secret or not sig_header:
        return False
    parts = {}
    v1_sigs = []
    for item in sig_header.split(","):
        if "=" not in item:
            continue
        k, v = item.strip().split("=", 1)
        if k == "v1":
            v1_sigs.append(v)
        else:
            parts[k] = v
    ts_raw = parts.get("t")
    if not ts_raw or not ts_raw.isdigit() or not v1_sigs:
        return False
    ts_val = int(ts_raw)
    if abs(int(time.time()) - ts_val) > tolerance_sec:
        return False

    signed_payload = f"{ts_val}.".encode("utf-8") + payload_bytes
    expected_v1 = hmac.new(
        webhook_secret.encode("utf-8"),
        signed_payload,
        hashlib.sha256,
    ).hexdigest()
    return any(hmac.compare_digest(expected_v1, candidate) for candidate in v1_sigs)
