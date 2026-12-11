from typing import Dict, List, Literal
from pydantic import BaseModel

PlanTier = Literal["free", "pro", "max"]
PlanRole = Literal["tier_free", "tier_pro", "tier_max"]


class PlanLimits(BaseModel):
    tier: PlanTier
    role: PlanRole
    display_name: str
    price_monthly_usd: int
    permissions: List[str]
    allow_gemini_audio: bool
    allow_gemini_llm: bool
    allow_live_dispatch: bool
    allow_scheduled_digests: bool
    max_voiceprint_profiles: int
    max_audio_minutes_per_month: int
    max_single_audio_seconds: int
    max_workspaces_owned: int
    chunk_window_sec: int


PLAN_CATALOG: Dict[str, PlanLimits] = {
    "free": PlanLimits(
        tier="free",
        role="tier_free",
        display_name="Free",
        price_monthly_usd=0,
        permissions=[
            "model:local_rules",
            "model:local_embeddings",
            "audio:web_worker_diarization",
            "tracker:mock",
        ],
        allow_gemini_audio=False,
        allow_gemini_llm=False,
        allow_live_dispatch=False,
        allow_scheduled_digests=False,
        max_voiceprint_profiles=3,
        max_audio_minutes_per_month=20,
        max_single_audio_seconds=300,  # 5 min max per audio clip
        max_workspaces_owned=1,
        chunk_window_sec=180,
    ),
    "pro": PlanLimits(
        tier="pro",
        role="tier_pro",
        display_name="Pro",
        price_monthly_usd=24,
        permissions=[
            "model:local_rules",
            "model:local_embeddings",
            "audio:web_worker_diarization",
            "model:gemini_llm",
            "model:gemini_audio",
            "audio:cloud_1h",
            "tracker:live",
        ],
        allow_gemini_audio=True,
        allow_gemini_llm=True,
        allow_live_dispatch=True,
        allow_scheduled_digests=False,
        max_voiceprint_profiles=25,
        max_audio_minutes_per_month=1200,  # 20 hours / month
        max_single_audio_seconds=3600,     # 1 hour max per upload
        max_workspaces_owned=3,
        chunk_window_sec=240,
    ),
    "max": PlanLimits(
        tier="max",
        role="tier_max",
        display_name="Max",
        price_monthly_usd=99,
        permissions=[
            "model:local_rules",
            "model:local_embeddings",
            "audio:web_worker_diarization",
            "model:gemini_llm",
            "model:gemini_audio",
            "audio:cloud_3h_chunked",
            "tracker:live",
            "digest:scheduled_webhook",
        ],
        allow_gemini_audio=True,
        allow_gemini_llm=True,
        allow_live_dispatch=True,
        allow_scheduled_digests=True,
        max_voiceprint_profiles=250,
        max_audio_minutes_per_month=10000,  # ~166 hours / month
        max_single_audio_seconds=10800,     # 3 hours max per upload
        max_workspaces_owned=20,
        chunk_window_sec=240,
    ),
}


def get_plan_limits(tier: str) -> PlanLimits:
    clean = (tier or "free").strip().lower()
    return PLAN_CATALOG.get(clean, PLAN_CATALOG["free"])


def has_plan_permission(limits: PlanLimits, permission: str) -> bool:
    return permission in limits.permissions
