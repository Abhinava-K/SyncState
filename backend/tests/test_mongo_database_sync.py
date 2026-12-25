import copy
import re
import sys
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.db_mongo import MongoDatabase  # noqa: E402
from app.security import create_access_token, verify_access_token  # noqa: E402
from app.config import settings  # noqa: E402


class _DeleteResult:
    def __init__(self, deleted_count: int):
        self.deleted_count = deleted_count


class _FakeCursor:
    def __init__(self, docs: list[dict]):
        self._docs = docs

    def sort(self, field: str, direction: int = 1):
        reverse = direction < 0
        self._docs.sort(key=lambda d: str(d.get(field) or ""), reverse=reverse)
        return self

    def __iter__(self):
        return iter(self._docs)


def _match_filter(doc: dict, flt: dict | None) -> bool:
    if not flt:
        return True
    for key, val in flt.items():
        if key == "$or":
            if not any(_match_filter(doc, sub) for sub in val):
                return False
            continue
        actual = doc.get(key)
        if isinstance(val, dict):
            if "$in" in val and actual not in val["$in"]:
                return False
            if "$ne" in val and actual == val["$ne"]:
                return False
            if "$regex" in val:
                flags = re.IGNORECASE if "i" in str(val.get("$options", "")) else 0
                if not isinstance(actual, str) or not re.search(val["$regex"], actual, flags):
                    return False
        else:
            if actual != val:
                return False
    return True


class _FakeCollection:
    def __init__(self):
        self.docs: list[dict] = []

    def create_index(self, *args, **kwargs):
        return None

    def find(self, flt: dict | None = None):
        return _FakeCursor([copy.deepcopy(d) for d in self.docs if _match_filter(d, flt)])

    def find_one(self, flt: dict | None = None):
        for d in self.docs:
            if _match_filter(d, flt):
                return copy.deepcopy(d)
        return None

    def count_documents(self, flt: dict | None = None) -> int:
        return sum(1 for d in self.docs if _match_filter(d, flt))

    def insert_one(self, doc: dict):
        self.docs.append(copy.deepcopy(doc))

    def insert_many(self, docs: list[dict]):
        for doc in docs:
            self.docs.append(copy.deepcopy(doc))

    def update_one(self, flt: dict, update: dict, upsert: bool = False):
        for d in self.docs:
            if _match_filter(d, flt):
                for k, v in update.get("$set", {}).items():
                    d[k] = copy.deepcopy(v)
                for k, v in update.get("$inc", {}).items():
                    d[k] = (d.get(k) or 0) + v
                return
        if upsert:
            new_doc = copy.deepcopy({k: v for k, v in flt.items() if not str(k).startswith("$")})
            for k, v in update.get("$setOnInsert", {}).items():
                new_doc[k] = copy.deepcopy(v)
            for k, v in update.get("$set", {}).items():
                new_doc[k] = copy.deepcopy(v)
            for k, v in update.get("$inc", {}).items():
                new_doc[k] = (new_doc.get(k) or 0) + v
            self.docs.append(new_doc)

    def update_many(self, flt: dict, update: dict):
        for d in self.docs:
            if _match_filter(d, flt):
                for k, v in update.get("$set", {}).items():
                    d[k] = copy.deepcopy(v)

    def delete_one(self, flt: dict) -> _DeleteResult:
        for i, d in enumerate(self.docs):
            if _match_filter(d, flt):
                del self.docs[i]
                return _DeleteResult(1)
        return _DeleteResult(0)

    def delete_many(self, flt: dict) -> _DeleteResult:
        before = len(self.docs)
        self.docs = [d for d in self.docs if not _match_filter(d, flt)]
        return _DeleteResult(before - len(self.docs))


class _FakeDatabase:
    def __init__(self):
        self._cols: dict[str, _FakeCollection] = {}

    def __getitem__(self, name: str) -> _FakeCollection:
        return self._cols.setdefault(name, _FakeCollection())


class _FakeMongoClient:
    def __init__(self):
        self._dbs: dict[str, _FakeDatabase] = {}

    def __getitem__(self, name: str) -> _FakeDatabase:
        return self._dbs.setdefault(name, _FakeDatabase())


class MongoMultiDeviceSyncTestCase(unittest.TestCase):
    def test_cross_device_persistence_tokens_and_entitlements(self) -> None:
        shared_cluster = _FakeMongoClient()

        # Device A connects first
        db_device_a = MongoDatabase("mongodb://fake:27017", "syncstate", client=shared_cluster)
        secret_a = db_device_a.get_or_create_shared_auth_secret("shared-cluster-secret-at-least-32-chars")
        settings.AUTH_SECRET = secret_a

        reg = db_device_a.create_user("alice@company.com", "Alice", "Secret123!", "Cloud Org")
        ws_id = reg["active_workspace"]["id"]
        token_a = create_access_token(reg["user"]["id"])

        # Save meeting, decision, open decision, action, person, credentials, usage, entitlement
        db_device_a.save_meeting("mtg_1", "Architecture Sync", "2026-12-25", [
            {"turn_index": 0, "speaker": "Alice (CTO)", "timestamp": "00:15", "text": "We decided to use MongoDB Atlas."}
        ], workspace_id=ws_id)
        db_device_a.save_decisions([{
            "id": "dec_1",
            "meeting_id": "mtg_1",
            "topic": "Database",
            "statement": "Use MongoDB Atlas across devices",
            "speaker": "Alice",
            "turn_index": 0,
            "verbatim_quote": "We decided to use MongoDB Atlas.",
            "embedding": [0.1, 0.2, 0.3],
        }], workspace_id=ws_id)
        db_device_a.save_action_items([{
            "id": "act_1",
            "meeting_id": "mtg_1",
            "task": "Provision MongoDB URI in .env",
            "assignee": "Alice",
            "deadline": "Friday",
            "turn_index": 0,
        }], workspace_id=ws_id)
        db_device_a.save_open_decisions([{
            "id": "od_1",
            "meeting_id": "mtg_1",
            "question": "Should we enable read replicas?",
            "topic": "Database",
            "raised_by": "Alice",
        }], workspace_id=ws_id)
        db_device_a.upsert_person_profile(ws_id, "Alice (CTO)", domains=["Database"], meeting_id="mtg_1")
        db_device_a.set_workspace_credentials(ws_id, integration_mode="live", github_repo="org/syncstate")
        db_device_a.grant_workspace_entitlement(ws_id, "pro", actor="stripe_webhook", billing_provider="stripe", subscription_id="sub_1")
        db_device_a.record_workspace_usage(ws_id, audio_seconds=120.0, meetings_delta=1)

        # Device B connects cleanly to the exact same Mongo cluster (simulating another laptop/server)
        db_device_b = MongoDatabase("mongodb://fake:27017", "syncstate", client=shared_cluster)
        secret_b = db_device_b.get_or_create_shared_auth_secret("different-fallback-should-not-override-0000")
        self.assertEqual(secret_a, secret_b)
        settings.AUTH_SECRET = secret_b

        # Device B validates Device A's JWT and signed Pro role entitlement seamlessly
        self.assertEqual(verify_access_token(token_a), reg["user"]["id"])
        plan_b = db_device_b.get_workspace_plan_and_usage(ws_id)
        self.assertEqual(plan_b["plan_tier"], "pro")
        self.assertEqual(plan_b["entitlement_role"], "tier_pro")
        self.assertEqual(plan_b["entitlement_status"], "active")
        self.assertEqual(plan_b["audio_minutes_used_this_month"], 2.0)

        # Device B sees identical synced data
        meetings_b = db_device_b.list_meetings(ws_id)
        self.assertEqual(len(meetings_b), 1)
        self.assertEqual(meetings_b[0]["id"], "mtg_1")
        self.assertEqual(len(db_device_b.get_decision_ledger(ws_id)), 1)
        self.assertEqual(len(db_device_b.get_open_decisions_by_meeting("mtg_1")), 1)
        self.assertEqual(db_device_b.get_action_lineage(ws_id)["total_actions"], 1)
        self.assertEqual(db_device_b.get_workspace_credentials(ws_id)["github_repo"], "org/syncstate")
        people_b = db_device_b.get_workspace_people(ws_id)
        self.assertEqual(len(people_b), 1)
        self.assertEqual(people_b[0]["role"], "CTO")


if __name__ == "__main__":
    unittest.main()
