import asyncio
import sys
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient
from app.main import app
from app.database import db
from app.security import _RATE_LIMIT_BUCKETS
from app.services.digest_service import digest_service
from app.services.tracker_service import tracker_service


class TestTask2Platform(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(app)

    def setUp(self) -> None:
        _RATE_LIMIT_BUCKETS.clear()

    def _register_user(self, suffix: str) -> dict:
        res = self.client.post(
            "/api/auth/register",
            json={
                "email": f"task2_{suffix}_{int(time.time() * 1000)}@syncstate.test",
                "name": f"Task2 {suffix}",
                "password": "StrongPassword!123",
                "organization_name": f"Org {suffix}",
            },
        )
        self.assertEqual(res.status_code, 200, res.text)
        return res.json()

    def test_01_multi_tenant_isolation_ledger_meeting_lineage_seed(self):
        # Seed default workspace with a decision so we can verify tenant B never sees ws_default
        db.reset_workspace_data("ws_default")
        seed_default = self.client.post("/api/seed", headers={"X-Workspace-Id": "ws_default"})
        self.assertEqual(seed_default.status_code, 200, seed_default.text)

        sess_a = self._register_user("tenant_a")
        sess_b = self._register_user("tenant_b")
        ws_a = sess_a["active_workspace"]["id"]
        ws_b = sess_b["active_workspace"]["id"]
        headers_a = {"Authorization": f"Bearer {sess_a['access_token']}", "X-Workspace-Id": ws_a}
        headers_b = {"Authorization": f"Bearer {sess_b['access_token']}", "X-Workspace-Id": ws_b}

        # Tenant A ingests a private meeting
        ing_a = self.client.post(
            "/api/meetings/ingest",
            json={
                "meeting_title": "Tenant A Secret Sync",
                "date": "2026-12-10",
                "raw_text": (
                    "Alice (00:10): We decided to use PostgreSQL for Tenant A analytics.\n"
                    "Bob (00:30): I will build the private telemetry exporter by Friday."
                ),
            },
            headers=headers_a,
        )
        self.assertEqual(ing_a.status_code, 200, ing_a.text)
        meeting_a_id = ing_a.json()["meeting_id"]

        # Tenant B's ledger must be completely empty (must NOT leak ws_default or Tenant A!)
        ledger_b = self.client.get("/api/meetings/memory/ledger", headers=headers_b)
        self.assertEqual(ledger_b.status_code, 200, ledger_b.text)
        self.assertEqual(len(ledger_b.json()), 0, "Tenant B ledger leaked ws_default or Tenant A decisions!")

        # Unauthenticated or cross-tenant reads on Tenant A meeting & action lineage must fail closed
        self.assertEqual(self.client.get(f"/api/meetings/{meeting_a_id}").status_code, 401)
        self.assertEqual(self.client.get(f"/api/meetings/{meeting_a_id}", headers=headers_b).status_code, 403)
        self.assertEqual(self.client.get("/api/actions/lineage", headers={"X-Workspace-Id": ws_a}).status_code, 401)
        self.assertEqual(self.client.get("/api/actions/lineage", headers=headers_b).status_code, 200)
        self.assertEqual(self.client.get("/api/actions/lineage", headers=headers_b).json()["total_actions"], 0)

        # Seeding Tenant B must NOT wipe Tenant A or ws_default
        seed_b = self.client.post("/api/seed", headers=headers_b)
        self.assertEqual(seed_b.status_code, 200, seed_b.text)
        get_a = self.client.get(f"/api/meetings/{meeting_a_id}", headers=headers_a)
        self.assertEqual(get_a.status_code, 200, "Seeding Tenant B wiped Tenant A's meeting!")

    def test_02_per_workspace_tracker_credentials_isolation(self):
        sess_a = self._register_user("creds_a")
        sess_b = self._register_user("creds_b")
        ws_a = sess_a["active_workspace"]["id"]
        ws_b = sess_b["active_workspace"]["id"]
        headers_a = {"Authorization": f"Bearer {sess_a['access_token']}", "X-Workspace-Id": ws_a}
        headers_b = {"Authorization": f"Bearer {sess_b['access_token']}", "X-Workspace-Id": ws_b}

        for ws_id in (ws_a, ws_b):
            db.grant_workspace_entitlement(
                workspace_id=ws_id,
                plan_tier="pro",
                actor="test_grant",
                billing_provider="admin_grant",
                subscription_id=f"sub_{ws_id}",
            )

        # Configure Tenant A for live mode + repo A
        upd_a = self.client.post(
            "/api/settings",
            json={
                "integration_mode": "live",
                "github_repo": "org-a/repo-a",
                "github_token": "ghp_secret_a",
            },
            headers=headers_a,
        )
        self.assertEqual(upd_a.status_code, 200, upd_a.text)

        # Tenant B sets repo B in mock mode -> must NOT see Tenant A's live mode or token
        upd_b = self.client.post(
            "/api/settings",
            json={
                "integration_mode": "mock",
                "github_repo": "org-b/repo-b",
            },
            headers=headers_b,
        )
        self.assertEqual(upd_b.status_code, 200, upd_b.text)

        cfg_a = self.client.get("/api/settings", headers=headers_a).json()
        cfg_b = self.client.get("/api/settings", headers=headers_b).json()
        self.assertEqual(cfg_a["integration_mode"], "live")
        self.assertEqual(cfg_a["github_repo"], "org-a/repo-a")
        self.assertTrue(cfg_a["github_configured"])

        self.assertEqual(cfg_b["integration_mode"], "mock")
        self.assertEqual(cfg_b["github_repo"], "org-b/repo-b")
        self.assertFalse(cfg_b["github_configured"])

        # Mock dispatch for Tenant B uses Tenant B's github_repo
        async def run_dispatch():
            db.save_meeting("m_cred_b", "Repo B Sync", "2026-12-10", [], workspace_id=ws_b)
            db.save_action_items([{
                "id": "act_cred_b",
                "meeting_id": "m_cred_b",
                "task": "Verify repo URL",
                "assignee": "Bob",
                "deadline": "Friday",
                "priority": "medium",
                "turn_index": 0,
                "verbatim_quote": "I will verify repo URL.",
                "is_approved": True,
            }], workspace_id=ws_b)
            tickets = await tracker_service.dispatch_action_items(["act_cred_b"], provider="github", workspace_id=ws_b, allow_live=True)
            self.assertIn("org-b/repo-b", tickets[0].url)

        asyncio.run(run_dispatch())

    def test_03_real_date_urgency_and_digest_webhook_dispatch(self):
        sess = self._register_user("digest_wh")
        ws_id = sess["active_workspace"]["id"]
        headers = {"Authorization": f"Bearer {sess['access_token']}", "X-Workspace-Id": ws_id}

        # Deterministic unit check on _evaluate_deadline_urgency with fixed clock
        fixed_now = datetime(2026, 12, 11, 12, 0, 0)
        u_24, h_24 = digest_service._evaluate_deadline_urgency("2026-12-11", now=fixed_now)
        u_48, h_48 = digest_service._evaluate_deadline_urgency("2026-12-12", now=fixed_now)
        u_norm, h_norm = digest_service._evaluate_deadline_urgency("2026-12-21", now=fixed_now)
        self.assertEqual(u_24, "critical_24h")
        self.assertEqual(u_48, "upcoming_48h")
        self.assertEqual(u_norm, "normal")
        self.assertGreater(h_norm, 48.0)

        now = datetime.now()
        due_today = now.strftime("%Y-%m-%d")
        due_tomorrow = (now + timedelta(days=1)).strftime("%Y-%m-%d")
        due_later = (now + timedelta(days=10)).strftime("%Y-%m-%d")

        db.save_meeting("m_dig_dates", "Deadline Check", now.strftime("%Y-%m-%d"), [], workspace_id=ws_id)
        db.save_action_items([
            {
                "id": "act_d1", "meeting_id": "m_dig_dates", "task": "Urgent DB patch",
                "assignee": "Alex", "deadline": due_today, "priority": "urgent",
                "turn_index": 0, "verbatim_quote": "Urgent patch.", "is_approved": True,
            },
            {
                "id": "act_d2", "meeting_id": "m_dig_dates", "task": "Prepare QA run",
                "assignee": "Alex", "deadline": due_tomorrow, "priority": "high",
                "turn_index": 1, "verbatim_quote": "Prepare QA.", "is_approved": True,
            },
            {
                "id": "act_d3", "meeting_id": "m_dig_dates", "task": "Long-term refactor",
                "assignee": "Alex", "deadline": due_later, "priority": "low",
                "turn_index": 2, "verbatim_quote": "Refactor later.", "is_approved": True,
            },
        ], workspace_id=ws_id)

        digest = digest_service.generate_weekly_digest(workspace_id=ws_id)
        alex = next(m for m in digest.members if m.assignee == "Alex")
        urgencies = {r.action_id: r.urgency for r in alex.reminders}
        self.assertEqual(urgencies["act_d1"], "critical_24h")
        self.assertIn(urgencies["act_d2"], ("critical_24h", "upcoming_48h"))
        self.assertEqual(urgencies["act_d3"], "normal")

        # Free plan blocks webhook dispatch
        blocked = self.client.post("/api/digests/weekly/dispatch", headers=headers)
        self.assertEqual(blocked.status_code, 403)

        # Grant Max plan and configure webhook URL
        db.grant_workspace_entitlement(
            workspace_id=ws_id,
            plan_tier="max",
            actor="test_grant",
            billing_provider="admin_grant",
            subscription_id="sub_max_wh",
        )
        self.client.post(
            "/api/settings",
            json={"digest_webhook_url": "https://hooks.slack.com/services/T00/B00/XXX"},
            headers=headers,
        )

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.text = "ok"
        with patch("app.services.digest_service.httpx.AsyncClient") as mock_client_cls:
            mock_client = AsyncMock()
            mock_client.post.return_value = mock_resp
            mock_client_cls.return_value.__aenter__.return_value = mock_client

            sent = self.client.post("/api/digests/weekly/dispatch", headers=headers)
            self.assertEqual(sent.status_code, 200, sent.text)
            self.assertEqual(sent.json()["status"], "dispatched")
            self.assertEqual(sent.json()["members_count"], 1)
            self.assertEqual(sent.json()["urgent_deadlines_count"], 2)
            mock_client.post.assert_called_once()


if __name__ == "__main__":
    unittest.main()
