from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from typing import Literal
from app.database import db
from app.security import check_rate_limit, get_client_ip

router = APIRouter(prefix="/api/contact", tags=["Contact & Privacy Requests"])


class ContactSubmissionRequest(BaseModel):
    inquiry_type: Literal["general", "security", "privacy", "enterprise"]
    name: str = Field(..., min_length=1, max_length=120)
    email: str = Field(..., min_length=3, max_length=180)
    message: str = Field(..., min_length=5, max_length=4000)
    consent_accepted: bool


@router.post("")
async def submit_contact_inquiry(payload: ContactSubmissionRequest, request: Request):
    check_rate_limit(f"contact:{get_client_ip(request)}", max_requests=5, window_seconds=60)
    if not payload.consent_accepted:
        raise HTTPException(status_code=400, detail="Explicit privacy consent is required.")
    if "@" not in payload.email:
        raise HTTPException(status_code=400, detail="Please enter a valid email address.")

    ref_id = db.save_contact_submission(
        inquiry_type=payload.inquiry_type,
        name=payload.name.strip(),
        email=payload.email.strip(),
        message=payload.message.strip(),
        consent_accepted=payload.consent_accepted,
    )
    return {
        "status": "received",
        "reference_id": ref_id,
        "message": "Your inquiry has been recorded.",
    }
