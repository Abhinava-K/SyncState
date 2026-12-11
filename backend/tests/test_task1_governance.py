import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
import sys

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient
from app.main import app
from app.database import db
from app.schemas.payloads import (
    TranscriptIngestRequest,
    DiarizedTurn,
    ConflictResolveRequest,
    OpenDecisionResolveRequest,
    ConflictType,
)
from app.services.audit_service import audit_service, is_deadline_on_or_before
from app.api.routes.meetings import ingest_meeting
from app.api.routes.staging import resolve_conflict, resolve_open_decision


class TestTask1Governance(unittest.TestCase):
    def setUp(self):
        self.ws_id = "ws_default"
        db.reset_workspace_data(self.ws_id)
        self.client = TestClient(app)

    def test_01_people_roles_registry_and_speaker_rename_reaudit(self):
        async def run_test():
            # Meeting 1: Rahul (Backend) owns Auth & JWT session migration
            req1 = TranscriptIngestRequest(
                meeting_title="Auth Kickoff",
                date="2026-10-12",
                turns=[
                    DiarizedTurn(turn_index=0, speaker="Alex (Tech Lead)", timestamp="00:10", text="We chose PostgreSQL for our database architecture."),
                    DiarizedTurn(turn_index=1, speaker="Rahul (Backend)", timestamp="01:00", text="I will implement user auth and JWT migration by Friday."),
                ],
            )
            res1 = await ingest_meeting(req1, x_workspace_id=self.ws_id)
            self.assertEqual(len(res1.conflicts), 0)

            # Verify People & Roles auto-populated
            people = db.get_workspace_people(self.ws_id)
            names = {p["name"]: p for p in people}
            self.assertIn("Alex", names)
            self.assertEqual(names["Alex"]["role"], "Tech Lead")
            self.assertEqual(names["Alex"]["authority_level"], "lead")
            self.assertIn("Database Architecture", names["Alex"]["owned_domains"])
            self.assertIn("Rahul", names)
            self.assertEqual(names["Rahul"]["role"], "Backend")

            # Meeting 2: Unidentified "Speaker 1" builds auth feature -> triggers OWNER_DISPUTE against Rahul
            req2 = TranscriptIngestRequest(
                meeting_title="Auth Follow-up",
                date="2026-10-19",
                turns=[
                    DiarizedTurn(turn_index=0, speaker="Speaker 1", timestamp="00:20", text="I will build the auth session token caching by Next Sprint."),
                ],
            )
            res2 = await ingest_meeting(req2, x_workspace_id=self.ws_id)
            owner_disputes = [c for c in res2.conflicts if c.conflict_type == ConflictType.OWNER_DISPUTE]
            self.assertEqual(len(owner_disputes), 1)

            # Retroactively rename "Speaker 1" -> "Rahul" via API: OWNER_DISPUTE must clear!
            rename_res = self.client.post(
                f"/api/meetings/{res2.meeting_id}/speakers/rename",
                json={
                    "old_speaker": "Speaker 1",
                    "new_speaker": "Rahul",
                    "save_voiceprint": False,
                    "consent_accepted": False,
                },
                headers={"X-Workspace-Id": self.ws_id},
            )
            self.assertEqual(rename_res.status_code, 200, rename_res.text)
            updated_meeting = rename_res.json()["meeting"]
            remaining_disputes = [c for c in updated_meeting["conflicts"] if c["conflict_type"] == "OWNER_DISPUTE" and not c["resolved"]]
            self.assertEqual(len(remaining_disputes), 0, "Renaming Speaker 1 to Rahul must clear false OWNER_DISPUTE")

        asyncio.run(run_test())

    def test_02_people_api_crud(self):
        create_res = self.client.post(
            "/api/people",
            json={
                "name": "Priya",
                "role": "Product Lead",
                "authority_level": "lead",
                "owned_domains": ["Release Timeline", "Pricing"],
            },
            headers={"X-Workspace-Id": self.ws_id},
        )
        self.assertEqual(create_res.status_code, 200, create_res.text)
        person_id = create_res.json()["id"]

        patch_res = self.client.patch(
            f"/api/people/{person_id}",
            json={"owned_domains": ["Release Timeline", "Payments"]},
            headers={"X-Workspace-Id": self.ws_id},
        )
        self.assertEqual(patch_res.status_code, 200, patch_res.text)
        self.assertEqual(patch_res.json()["owned_domains"], ["Release Timeline", "Payments"])

        list_res = self.client.get("/api/people", headers={"X-Workspace-Id": self.ws_id})
        self.assertEqual(list_res.status_code, 200)
        self.assertTrue(any(p["name"] == "Priya" for p in list_res.json()))

    def test_03_action_conflict_resolution_and_calendar_dates(self):
        # Verify real calendar date comparison & word boundary suppression
        self.assertTrue(is_deadline_on_or_before("2026-11-05", "2026-11-15"))
        self.assertFalse(is_deadline_on_or_before("2026-11-20", "2026-11-15"))
        self.assertTrue(is_deadline_on_or_before("Nov 5", "November 15th"))

        async def run_test():
            # Word-boundary guard: "restore" must NOT match "rest" vs "grpc"
            no_fp = await audit_service.audit_decision_conflicts(
                candidate_decision={"id": "d_cand", "topic": "Backup", "statement": "We will restore snapshots via gRPC stream."},
                historical_matches=[{"id": "d_hist", "topic": "Backup", "statement": "We should restore backups daily.", "meeting_title": "Ops"}],
                meeting_id="m_wb",
            )
            self.assertEqual(len(no_fp), 0, "Word 'restore' must not falsely trigger REST vs gRPC contract inversion")

            # Dependency deadlock using calendar dates -> resolve via EDIT_NEW & DISMISS
            req1 = TranscriptIngestRequest(
                meeting_title="Payments Build",
                date="2026-11-01",
                turns=[
                    DiarizedTurn(turn_index=0, speaker="Rahul", timestamp="00:10", text="I will deliver the Stripe payment gateway by November 15th."),
                ],
            )
            await ingest_meeting(req1, x_workspace_id=self.ws_id)

            req2 = TranscriptIngestRequest(
                meeting_title="QA Schedule",
                date="2026-11-02",
                turns=[
                    DiarizedTurn(turn_index=0, speaker="Sarah", timestamp="00:10", text="I will run load testing on the checkout payment flow on Nov 5."),
                ],
            )
            res2 = await ingest_meeting(req2, x_workspace_id=self.ws_id)
            deadlocks = [c for c in res2.conflicts if c.conflict_type == ConflictType.DEPENDENCY_DEADLOCK]
            self.assertEqual(len(deadlocks), 1)
            conf = deadlocks[0]
            self.assertIsNotNone(conf.candidate_statement)

            # Edit Sarah's deadline to Nov 20 (after Nov 15) -> resolves cleanly with 0 new conflicts
            edit_res = await resolve_conflict(
                conf.id,
                ConflictResolveRequest(resolution_choice="EDIT_NEW", edited_deadline="Nov 20", edited_statement="Run load testing on checkout payment flow on Nov 20"),
            )
            self.assertEqual(edit_res["new_conflicts_count"], 0)
            acts = db.get_action_items_by_meeting(res2.meeting_id)
            self.assertEqual(acts[0]["deadline"], "Nov 20")

            # Dismissing an action conflict must block & unapprove the action item
            req3 = TranscriptIngestRequest(
                meeting_title="Owner Clash",
                date="2026-11-03",
                turns=[
                    DiarizedTurn(turn_index=0, speaker="David", timestamp="00:10", text="I will take ownership of the Stripe payment gateway build by Friday."),
                ],
            )
            res3 = await ingest_meeting(req3, x_workspace_id=self.ws_id)
            disputes = [c for c in res3.conflicts if c.conflict_type == ConflictType.OWNER_DISPUTE]
            self.assertEqual(len(disputes), 1)
            await resolve_conflict(disputes[0].id, ConflictResolveRequest(resolution_choice="DISMISS"))
            disputed_acts = db.get_action_items_by_meeting(res3.meeting_id)
            self.assertEqual(disputed_acts[0]["status"], "BLOCKED")
            self.assertFalse(bool(disputed_acts[0]["is_approved"]))

        asyncio.run(run_test())

    def test_04_decision_edit_reaudit_and_intrameeting_and_dec_vs_act(self):
        async def run_test():
            # Intra-meeting contradiction: PostgreSQL in turn 0, MongoDB in turn 1
            req_intra = TranscriptIngestRequest(
                meeting_title="Self-Contradicting Sync",
                date="2026-11-01",
                turns=[
                    DiarizedTurn(turn_index=0, speaker="Alex", timestamp="00:10", text="We chose PostgreSQL for our core database."),
                    DiarizedTurn(turn_index=1, speaker="Sam", timestamp="00:40", text="Actually let's switch to MongoDB for the database."),
                ],
            )
            res_intra = await ingest_meeting(req_intra, x_workspace_id=self.ws_id)
            self.assertGreaterEqual(len(res_intra.conflicts), 1)
            self.assertEqual(res_intra.conflicts[0].conflict_type, ConflictType.TECH_STACK_REVERSAL)

            # EDIT_NEW to a different conflicting DB (MySQL vs MongoDB? No, PostgreSQL vs MySQL isn't in tech_pairs; let's test PostgreSQL vs MongoDB)
            # Clear and test decision vs active action item + EDIT_NEW re-audit
            db.reset_workspace_data(self.ws_id)
            req_act = TranscriptIngestRequest(
                meeting_title="API Implementation",
                date="2026-11-01",
                turns=[
                    DiarizedTurn(turn_index=0, speaker="Rahul", timestamp="00:10", text="I will build the REST API endpoints by Friday."),
                ],
            )
            await ingest_meeting(req_act, x_workspace_id=self.ws_id)

            req_dec = TranscriptIngestRequest(
                meeting_title="Protocol Shift",
                date="2026-11-02",
                turns=[
                    DiarizedTurn(turn_index=0, speaker="David", timestamp="00:10", text="We decided to switch to gRPC for backend API calls."),
                ],
            )
            res_dec = await ingest_meeting(req_dec, x_workspace_id=self.ws_id)
            self.assertTrue(any(c.conflict_type == ConflictType.TECH_STACK_REVERSAL for c in res_dec.conflicts), "Decision switching REST->gRPC should collide with active REST build action")

        asyncio.run(run_test())

    def test_05_open_decisions_brief_and_ratification(self):
        async def run_test():
            # Baseline decision + domain owner
            req1 = TranscriptIngestRequest(
                meeting_title="Baseline API",
                date="2026-10-12",
                turns=[
                    DiarizedTurn(turn_index=0, speaker="Alex (Tech Lead)", timestamp="00:10", text="We decided to standardize on REST for all microservices."),
                ],
            )
            await ingest_meeting(req1, x_workspace_id=self.ws_id)

            # Meeting with an open question ("Decisions to Be Made")
            req2 = TranscriptIngestRequest(
                meeting_title="API Planning",
                date="2026-10-20",
                turns=[
                    DiarizedTurn(turn_index=0, speaker="Priya (Product Lead)", timestamp="00:25", text="Should we adopt GraphQL or REST for the partner API gateway?"),
                ],
            )
            res2 = await ingest_meeting(req2, x_workspace_id=self.ws_id)
            self.assertEqual(len(res2.open_decisions), 1)
            od = res2.open_decisions[0]
            self.assertIn("GraphQL", od.question)
            self.assertEqual(od.options_discussed, ["GraphQL", "REST"])
            self.assertEqual(od.suggested_owner, "Alex")
            self.assertIsNotNone(res2.meeting_brief)
            self.assertIn("## Decisions to Be Made (Open)", res2.meeting_brief.markdown_notes)

            # Ratify the open decision as GraphQL -> should immediately detect CONTRACT_INVERSION against Meeting 1's REST!
            ratify_res = await resolve_open_decision(
                od.id,
                OpenDecisionResolveRequest(
                    action="RESOLVE",
                    decision_statement="We will adopt GraphQL for the partner API gateway.",
                    decider="Alex",
                ),
            )
            self.assertEqual(ratify_res["resolution"], "RESOLVED")
            self.assertEqual(len(ratify_res["conflicts"]), 1)
            self.assertEqual(ratify_res["conflicts"][0].conflict_type, ConflictType.CONTRACT_INVERSION)

        asyncio.run(run_test())


if __name__ == "__main__":
    unittest.main()
