import hashlib
import hmac
import json
import os
import struct
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# Isolate SQLite DB per test suite run
_TMP_DB = tempfile.NamedTemporaryFile(prefix="syncstate_test_", suffix=".db", delete=False)
_TMP_DB.close()
os.environ["DATABASE_PATH"] = _TMP_DB.name
os.environ["AUTH_SECRET"] = "test-auth-secret-at-least-32-chars-long-0001"

from fastapi.testclient import TestClient  # noqa: E402

from app.config import settings  # noqa: E402
from app.database import db  # noqa: E402
from app.main import app  # noqa: E402
from app.plans import PLAN_CATALOG, get_plan_limits  # noqa: E402


def _make_wav_bytes(duration_sec: float, sample_rate: int = 16000) -> bytes:
    """Create a minimal valid RIFF PCM WAV buffer of an exact duration."""
    num_samples = max(1, int(duration_sec * sample_rate))
    data_size = num_samples * 2
    byte_rate = sample_rate * 2
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + data_size,
        b"WAVE",
        b"fmt ",
        16,
        1,
        1,
        sample_rate,
        byte_rate,
        2,
        16,
        b"data",
        data_size,
    )
    return header + (b"\x00\x00" * num_samples)


def _stripe_sig_header(payload: bytes, secret: str, timestamp: int | None = None) -> str:
    ts = timestamp if timestamp is not None else int(time.time())
    signed = f"{ts}.".encode("utf-8") + payload
    v1 = hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()
    return f"t={ts},v1={v1}"


class TierRoleSecurityTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(app)
        cls.created_user_ids: list[str] = []

    @classmethod
    def tearDownClass(cls) -> None:
        for uid in cls.created_user_ids:
            try:
                db.delete_user_account(uid)
            except Exception:
                pass

    def _register_user(self, suffix: str) -> dict:
        res = self.client.post(
            "/api/auth/register",
            json={
                "email": f"user_{suffix}_{int(time.time() * 1000)}@syncstate.test",
                "name": f"User {suffix}",
                "password": "StrongPassword!123",
                "organization_name": f"Org {suffix}",
            },
        )
        self.assertEqual(res.status_code, 200, res.text)
        data = res.json()
        self.created_user_ids.append(data["user"]["id"])
        return data

    def test_01_no_byok_and_role_definitions(self) -> None:
        for tier in ("free", "pro", "max"):
            limits = get_plan_limits(tier)
            self.assertFalse(hasattr(limits, "allow_byok"))
            self.assertEqual(limits.role, f"tier_{tier}")
        self.assertFalse(PLAN_CATALOG["free"].allow_gemini_llm)
        self.assertFalse(PLAN_CATALOG["free"].allow_gemini_audio)
        self.assertFalse(PLAN_CATALOG["free"].allow_live_dispatch)
        self.assertTrue(PLAN_CATALOG["pro"].allow_gemini_llm)
        self.assertTrue(PLAN_CATALOG["pro"].allow_gemini_audio)
        self.assertTrue(PLAN_CATALOG["pro"].allow_live_dispatch)
        self.assertFalse(PLAN_CATALOG["pro"].allow_scheduled_digests)
        self.assertTrue(PLAN_CATALOG["max"].allow_scheduled_digests)

    def test_02_unpaid_user_cannot_claim_pro_or_max_via_api(self) -> None:
        # Anonymous caller blocked even on ws_default
        anon_res = self.client.post(
            "/api/auth/plan",
            json={"plan_tier": "pro"},
            headers={"X-Workspace-Id": "ws_default"},
        )
        self.assertEqual(anon_res.status_code, 401)

        sess = self._register_user("unpaid")
        ws_id = sess["active_workspace"]["id"]
        headers = {"Authorization": f"Bearer {sess['access_token']}", "X-Workspace-Id": ws_id}

        self.assertEqual(sess["active_workspace"]["plan_tier"], "free")
        self.assertEqual(sess["active_workspace"]["entitlement_role"], "tier_free")

        for paid_tier in ("pro", "max"):
            res = self.client.post("/api/auth/plan", json={"plan_tier": paid_tier}, headers=headers)
            self.assertEqual(res.status_code, 402, f"Expected 402 for {paid_tier}, got {res.status_code}")

        plan_res = self.client.get("/api/auth/plan", headers=headers)
        self.assertEqual(plan_res.status_code, 200)
        body = plan_res.json()
        self.assertEqual(body["plan_tier"], "free")
        self.assertEqual(body["entitlement_role"], "tier_free")
        self.assertNotIn("allow_byok", body)
        self.assertNotIn("custom_gemini_key_configured", body)

    def test_03_db_tampering_and_expired_entitlement_fail_closed_to_free(self) -> None:
        sess = self._register_user("tamper")
        ws_id = sess["active_workspace"]["id"]
        headers = {"Authorization": f"Bearer {sess['access_token']}", "X-Workspace-Id": ws_id}

        # Case A: Attacker flips workspaces.plan_tier directly in DB without entitlement signature
        if hasattr(db, "db"):
            db.db["workspaces"].update_one({"id": ws_id}, {"$set": {"plan_tier": "max"}})
        else:
            with db.get_connection() as conn:
                conn.execute("UPDATE workspaces SET plan_tier = 'max' WHERE id = ?", (ws_id,))
                conn.commit()
        res_a = self.client.get("/api/auth/plan", headers=headers).json()
        self.assertEqual(res_a["plan_tier"], "free")
        self.assertEqual(res_a["entitlement_role"], "tier_free")
        self.assertEqual(res_a["entitlement_status"], "invalid_signature")

        # Case B: Forged HMAC signature inside workspace_entitlements
        if hasattr(db, "db"):
            db.db["workspace_entitlements"].update_one(
                {"workspace_id": ws_id},
                {
                    "$set": {
                        "workspace_id": ws_id,
                        "plan_tier": "max",
                        "entitlement_role": "tier_max",
                        "billing_provider": "stripe",
                        "external_subscription_id": "sub_fake",
                        "status": "active",
                        "expires_at": "",
                        "entitlement_sig": "forged_sig",
                        "granted_by": "attacker",
                    }
                },
                upsert=True,
            )
        else:
            with db.get_connection() as conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO workspace_entitlements (
                        workspace_id, plan_tier, entitlement_role, billing_provider,
                        external_subscription_id, status, expires_at, entitlement_sig, granted_by
                    ) VALUES (?, 'max', 'tier_max', 'stripe', 'sub_fake', 'active', '', 'forged_sig', 'attacker')
                    """,
                    (ws_id,),
                )
                conn.commit()
        res_b = self.client.get("/api/auth/plan", headers=headers).json()
        self.assertEqual(res_b["plan_tier"], "free")
        self.assertEqual(res_b["entitlement_status"], "invalid_signature")

        # Case C: Genuine grant whose expiration timestamp has elapsed
        expired_iso = (datetime.utcnow() - timedelta(days=1)).isoformat()
        db.grant_workspace_entitlement(
            workspace_id=ws_id,
            plan_tier="pro",
            actor="test_expiry",
            billing_provider="stripe",
            subscription_id="sub_exp",
            expires_at=expired_iso,
        )
        res_c = self.client.get("/api/auth/plan", headers=headers).json()
        self.assertEqual(res_c["plan_tier"], "free")
        self.assertEqual(res_c["entitlement_role"], "tier_free")
        self.assertEqual(res_c["entitlement_status"], "expired")

    def test_04_admin_grant_security_and_non_admin_rbac(self) -> None:
        sess_owner = self._register_user("owner")
        sess_other = self._register_user("other")
        ws_id = sess_owner["active_workspace"]["id"]

        # Admin endpoint fails closed when secret is missing or mismatched
        with patch.object(settings, "BILLING_ADMIN_SECRET", "super-secret-admin-key-min-24-chars"):
            bad = self.client.post(
                "/api/billing/admin/grant",
                json={"workspace_id": ws_id, "plan_tier": "pro"},
                headers={"X-Billing-Admin-Key": "wrong-key"},
            )
            self.assertEqual(bad.status_code, 403)

            good = self.client.post(
                "/api/billing/admin/grant",
                json={"workspace_id": ws_id, "plan_tier": "pro", "expires_days": 30},
                headers={"X-Billing-Admin-Key": "super-secret-admin-key-min-24-chars"},
            )
            self.assertEqual(good.status_code, 200, good.text)
            self.assertEqual(good.json()["plan_tier"], "pro")
            self.assertEqual(good.json()["entitlement_role"], "tier_pro")
            self.assertEqual(good.json()["entitlement_status"], "active")

        # Cross-tenant user cannot read, configure, or downgrade owner's workspace
        other_headers = {"Authorization": f"Bearer {sess_other['access_token']}", "X-Workspace-Id": ws_id}
        self.assertEqual(self.client.get("/api/auth/plan", headers=other_headers).status_code, 403)
        self.assertEqual(
            self.client.post("/api/auth/plan", json={"plan_tier": "free"}, headers=other_headers).status_code,
            403,
        )

        # Non-admin member inside the workspace also cannot downgrade billing
        if hasattr(db, "db"):
            db.db["workspace_members"].update_one(
                {"workspace_id": ws_id, "user_id": sess_other["user"]["id"]},
                {"$set": {"workspace_id": ws_id, "user_id": sess_other["user"]["id"], "role": "member"}},
                upsert=True,
            )
        else:
            with db.get_connection() as conn:
                conn.execute(
                    "INSERT INTO workspace_members (workspace_id, user_id, role) VALUES (?, ?, 'member')",
                    (ws_id, sess_other["user"]["id"]),
                )
                conn.commit()
        self.assertEqual(
            self.client.post("/api/auth/plan", json={"plan_tier": "free"}, headers=other_headers).status_code,
            403,
        )

        # Owner can downgrade back to Free cleanly
        owner_headers = {"Authorization": f"Bearer {sess_owner['access_token']}", "X-Workspace-Id": ws_id}
        down = self.client.post("/api/auth/plan", json={"plan_tier": "free"}, headers=owner_headers)
        self.assertEqual(down.status_code, 200)
        self.assertEqual(down.json()["plan_tier"], "free")
        self.assertEqual(down.json()["entitlement_role"], "tier_free")

    def test_05_stripe_webhook_hmac_replay_and_revocation(self) -> None:
        sess = self._register_user("stripe_wh")
        ws_id = sess["active_workspace"]["id"]
        headers = {"Authorization": f"Bearer {sess['access_token']}", "X-Workspace-Id": ws_id}
        wh_secret = "whsec_test_stripe_signing_secret_32bytes"

        event_payload = {
            "id": f"evt_stripe_{int(time.time() * 1000)}",
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "id": "cs_test_123",
                    "subscription": "sub_live_123",
                    "payment_status": "paid",
                    "client_reference_id": ws_id,
                    "metadata": {"workspace_id": ws_id, "plan_tier": "max"},
                }
            },
        }
        raw = json.dumps(event_payload).encode("utf-8")

        with patch.object(settings, "STRIPE_WEBHOOK_SECRET", wh_secret):
            # Missing / invalid signature -> 401
            self.assertEqual(self.client.post("/api/billing/webhook", content=raw).status_code, 401)
            stale_sig = _stripe_sig_header(raw, wh_secret, timestamp=int(time.time()) - 900)
            self.assertEqual(
                self.client.post("/api/billing/webhook", content=raw, headers={"Stripe-Signature": stale_sig}).status_code,
                401,
            )

            # Valid signature activates Max role
            valid_sig = _stripe_sig_header(raw, wh_secret)
            ok = self.client.post("/api/billing/webhook", content=raw, headers={"Stripe-Signature": valid_sig})
            self.assertEqual(ok.status_code, 200, ok.text)
            self.assertEqual(ok.json()["status"], "processed")

            plan = self.client.get("/api/auth/plan", headers=headers).json()
            self.assertEqual(plan["plan_tier"], "max")
            self.assertEqual(plan["entitlement_role"], "tier_max")

            # Exact event replay returns already_processed idempotently
            rep = self.client.post("/api/billing/webhook", content=raw, headers={"Stripe-Signature": valid_sig})
            self.assertEqual(rep.status_code, 200)
            self.assertEqual(rep.json()["status"], "already_processed")

            # Subscription deletion revokes role back to tier_free
            cancel_evt = {
                "id": f"evt_cancel_{int(time.time() * 1000)}",
                "type": "customer.subscription.deleted",
                "data": {"object": {"id": "sub_live_123", "metadata": {"workspace_id": ws_id}}},
            }
            cancel_raw = json.dumps(cancel_evt).encode("utf-8")
            cancel_sig = _stripe_sig_header(cancel_raw, wh_secret)
            rev = self.client.post("/api/billing/webhook", content=cancel_raw, headers={"Stripe-Signature": cancel_sig})
            self.assertEqual(rev.status_code, 200)
            self.assertEqual(self.client.get("/api/auth/plan", headers=headers).json()["entitlement_role"], "tier_free")

    def test_06_role_based_settings_and_ai_model_gating(self) -> None:
        sess = self._register_user("gating")
        ws_id = sess["active_workspace"]["id"]
        headers = {"Authorization": f"Bearer {sess['access_token']}", "X-Workspace-Id": ws_id}

        # Free role blocks live dispatch, tracker secrets, and scheduled digest webhook
        self.assertEqual(
            self.client.post("/api/settings", json={"integration_mode": "live"}, headers=headers).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                "/api/settings",
                json={"digest_webhook_url": "https://hooks.slack.com/services/T/B/X"},
                headers=headers,
            ).status_code,
            403,
        )

        # Free tier NEVER triggers Gemini LLM APIs even if GEMINI_API_KEY is configured on server
        with (
            patch.object(settings, "GEMINI_API_KEY", "server-platform-gemini-key"),
            patch("app.services.extractor_service.extractor_service._call_gemini_extractor", new=AsyncMock()) as mock_ext,
            patch("app.services.audit_service.audit_service._call_gemini_auditor", new=AsyncMock()) as mock_aud,
        ):
            ingest_res = self.client.post(
                "/api/meetings/ingest",
                json={
                    "meeting_title": "Free Tier Sync",
                    "date": "2026-12-10",
                    "raw_text": (
                        "Alex (00:10): We decided to use PostgreSQL for telemetry.\n"
                        "Maya (00:45): I will prepare the benchmark report by Friday."
                    ),
                },
                headers=headers,
            )
            self.assertEqual(ingest_res.status_code, 200, ingest_res.text)
            mock_ext.assert_not_called()
            mock_aud.assert_not_called()
            data = ingest_res.json()
            self.assertGreaterEqual(len(data["decisions"]), 1)
            self.assertGreaterEqual(len(data["action_items"]), 1)

            # Free tier audio upload > 300s is rejected with 402
            long_wav = _make_wav_bytes(320.0)
            up_res = self.client.post(
                "/api/meetings/upload",
                files={"file": ("long.wav", long_wav, "audio/wav")},
                data={"meeting_title": "Long Call", "date": "2026-12-10"},
                headers=headers,
            )
            self.assertEqual(up_res.status_code, 402)

            # Pro role unlocks Gemini LLM & Live API settings, still blocks Max webhook
            db.grant_workspace_entitlement(
                workspace_id=ws_id,
                plan_tier="pro",
                actor="test_grant",
                billing_provider="admin_grant",
                subscription_id="sub_pro_1",
            )
            self.assertEqual(
                self.client.post("/api/settings", json={"integration_mode": "live"}, headers=headers).status_code,
                200,
            )
            self.assertEqual(
                self.client.post(
                    "/api/settings",
                    json={"digest_webhook_url": "https://hooks.slack.com/services/T/B/X"},
                    headers=headers,
                ).status_code,
                403,
            )

            # Max role unlocks scheduled digest webhook
            db.grant_workspace_entitlement(
                workspace_id=ws_id,
                plan_tier="max",
                actor="test_grant",
                billing_provider="admin_grant",
                subscription_id="sub_max_1",
            )
            self.assertEqual(
                self.client.post(
                    "/api/settings",
                    json={"digest_webhook_url": "https://hooks.slack.com/services/T/B/X"},
                    headers=headers,
                ).status_code,
                200,
            )


if __name__ == "__main__":
    unittest.main()
