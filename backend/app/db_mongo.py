import hashlib
import hmac
import json
import os
import re
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional


class MongoDatabase:
    """MongoDB persistence backend mirroring the complete SyncState Database API."""

    def __init__(self, mongo_uri: str, db_name: str = "syncstate", client: Any = None):
        if client is not None:
            self.client = client
        else:
            from pymongo import MongoClient

            kwargs: Dict[str, Any] = {"serverSelectionTimeoutMS": 5000}
            if "mongodb+srv://" in mongo_uri or "tls=true" in mongo_uri.lower() or "ssl=true" in mongo_uri.lower():
                try:
                    import certifi

                    kwargs["tlsCAFile"] = certifi.where()
                except ImportError:
                    pass
            self.client = MongoClient(mongo_uri, **kwargs)

        self.db_name = db_name
        self.db = self.client[db_name]
        self.init_schema()

    @staticmethod
    def _now_iso() -> str:
        return datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")

    @staticmethod
    def _clean(doc: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if not doc:
            return None
        out = dict(doc)
        out.pop("_id", None)
        return out

    @staticmethod
    def _clean_many(docs: Any) -> List[Dict[str, Any]]:
        return [MongoDatabase._clean(d) for d in docs if d is not None]  # type: ignore[misc]

    def _hash_password(self, password: str, salt: Optional[str] = None) -> tuple[str, str]:
        if not salt:
            salt = os.urandom(16).hex()
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
        return f"pbkdf2${dk.hex()}", salt

    def _verify_password(self, password: str, salt: str, stored_hash: str) -> bool:
        if stored_hash.startswith("pbkdf2$"):
            expected, _ = self._hash_password(password, salt)
            return hmac.compare_digest(expected, stored_hash)
        legacy = hashlib.sha256((password + salt).encode("utf-8")).hexdigest()
        return hmac.compare_digest(legacy, stored_hash)

    def _ensure_indexes(self) -> None:
        try:
            self.db["users"].create_index("id", unique=True)
            self.db["users"].create_index("email", unique=True)
            self.db["workspaces"].create_index("id", unique=True)
            self.db["workspaces"].create_index("slug", unique=True)
            self.db["workspaces"].create_index("owner_id")
            self.db["workspace_members"].create_index([("workspace_id", 1), ("user_id", 1)], unique=True)
            self.db["workspace_members"].create_index("user_id")
            self.db["meetings"].create_index("id", unique=True)
            self.db["meetings"].create_index([("workspace_id", 1), ("created_at", -1)])
            self.db["decisions"].create_index("id", unique=True)
            self.db["decisions"].create_index([("workspace_id", 1), ("status", 1)])
            self.db["decisions"].create_index("meeting_id")
            self.db["open_decisions"].create_index("id", unique=True)
            self.db["open_decisions"].create_index("meeting_id")
            self.db["action_items"].create_index("id", unique=True)
            self.db["action_items"].create_index([("workspace_id", 1), ("status", 1)])
            self.db["action_items"].create_index("meeting_id")
            self.db["action_history"].create_index("id", unique=True)
            self.db["action_history"].create_index([("action_id", 1), ("created_at", 1)])
            self.db["action_history"].create_index("meeting_id")
            self.db["conflicts"].create_index("id", unique=True)
            self.db["conflicts"].create_index("meeting_id")
            self.db["speaker_profiles"].create_index("id", unique=True)
            self.db["speaker_profiles"].create_index([("workspace_id", 1), ("name", 1)], unique=True)
            self.db["meeting_speaker_clusters"].create_index("id", unique=True)
            self.db["meeting_speaker_clusters"].create_index([("meeting_id", 1), ("workspace_id", 1)])
            self.db["speaker_profile_sources"].create_index([("profile_id", 1), ("meeting_id", 1)], unique=True)
            self.db["ingest_jobs"].create_index("id", unique=True)
            self.db["ingest_jobs"].create_index([("id", 1), ("workspace_id", 1)])
            self.db["workspace_usage"].create_index([("workspace_id", 1), ("month_key", 1)], unique=True)
            self.db["workspace_entitlements"].create_index("workspace_id", unique=True)
            self.db["billing_audit_events"].create_index("event_id", unique=True)
            self.db["workspace_people"].create_index("id", unique=True)
            self.db["workspace_people"].create_index([("workspace_id", 1), ("name", 1)], unique=True)
        except Exception:
            pass

    def init_schema(self) -> None:
        self._ensure_indexes()
        if not self.db["users"].find_one({"email": "demo@syncstate.io"}):
            user_id = "user_demo"
            pwd_hash, salt = self._hash_password("syncstate123")
            self.db["users"].update_one(
                {"id": user_id},
                {
                    "$setOnInsert": {
                        "id": user_id,
                        "email": "demo@syncstate.io",
                        "name": "Abhinava K (Architect)",
                        "password_hash": pwd_hash,
                        "salt": salt,
                        "avatar_url": None,
                        "created_at": self._now_iso(),
                    }
                },
                upsert=True,
            )
        if not self.db["workspaces"].find_one({"id": "ws_default"}):
            self.db["workspaces"].update_one(
                {"id": "ws_default"},
                {
                    "$setOnInsert": {
                        "id": "ws_default",
                        "name": "Core Engineering Team",
                        "slug": "core-eng",
                        "owner_id": "user_demo",
                        "voiceprints_enabled": True,
                        "plan_tier": "free",
                        "digest_webhook_url": None,
                        "integration_mode": None,
                        "github_token": None,
                        "github_repo": None,
                        "linear_api_key": None,
                        "created_at": self._now_iso(),
                    }
                },
                upsert=True,
            )
        self.db["workspace_members"].update_one(
            {"workspace_id": "ws_default", "user_id": "user_demo"},
            {"$setOnInsert": {"workspace_id": "ws_default", "user_id": "user_demo", "role": "admin"}},
            upsert=True,
        )

    def get_or_create_shared_auth_secret(self, fallback_secret: str) -> str:
        """Share a single AUTH_SECRET across all devices/containers when AUTH_SECRET env is unset."""
        existing = self.db["_system_config"].find_one({"id": "auth_secret"})
        if existing and isinstance(existing.get("value"), str) and len(existing["value"]) >= 32:
            return existing["value"]
        self.db["_system_config"].update_one(
            {"id": "auth_secret"},
            {"$setOnInsert": {"id": "auth_secret", "value": fallback_secret, "created_at": self._now_iso()}},
            upsert=True,
        )
        stored = self.db["_system_config"].find_one({"id": "auth_secret"})
        if stored and isinstance(stored.get("value"), str):
            return stored["value"]
        return fallback_secret

    # --- Auth & Workspace Methods ---
    def create_user(self, email: str, name: str, password: str, org_name: str = "Engineering Org") -> Dict[str, Any]:
        clean_email = email.lower()
        if self.db["users"].find_one({"email": clean_email}):
            raise ValueError("An account with this email already exists.")

        user_id = f"user_{uuid.uuid4().hex[:8]}"
        pwd_hash, salt = self._hash_password(password)
        self.db["users"].insert_one({
            "id": user_id,
            "email": clean_email,
            "name": name,
            "password_hash": pwd_hash,
            "salt": salt,
            "avatar_url": None,
            "created_at": self._now_iso(),
        })

        ws_slug = "".join(c for c in org_name.lower().replace(" ", "-") if c.isalnum() or c == "-") or "team"
        ws_slug = f"{ws_slug}-{uuid.uuid4().hex[:4]}"
        ws_id = f"ws_{uuid.uuid4().hex[:8]}"

        self.db["workspaces"].insert_one({
            "id": ws_id,
            "name": org_name,
            "slug": ws_slug,
            "owner_id": user_id,
            "voiceprints_enabled": True,
            "plan_tier": "free",
            "digest_webhook_url": None,
            "integration_mode": None,
            "github_token": None,
            "github_repo": None,
            "linear_api_key": None,
            "created_at": self._now_iso(),
        })
        self.db["workspace_members"].insert_one({
            "workspace_id": ws_id,
            "user_id": user_id,
            "role": "admin",
        })

        return {
            "user": {"id": user_id, "email": clean_email, "name": name},
            "active_workspace": {
                "id": ws_id,
                "name": org_name,
                "slug": ws_slug,
                "role": "admin",
                "plan_tier": "free",
                "entitlement_role": "tier_free",
            },
            "workspaces": [{
                "id": ws_id,
                "name": org_name,
                "slug": ws_slug,
                "role": "admin",
                "plan_tier": "free",
                "entitlement_role": "tier_free",
            }],
        }

    def verify_user(self, email: str, password: str) -> Optional[Dict[str, Any]]:
        user_data = self._clean(self.db["users"].find_one({"email": email.lower()}))
        if not user_data:
            return None
        if not self._verify_password(password, user_data["salt"], user_data["password_hash"]):
            return None

        workspaces = self.get_user_workspaces(user_data["id"])
        active_ws = workspaces[0] if workspaces else {
            "id": "ws_default",
            "name": "Default Workspace",
            "slug": "default",
            "role": "admin",
            "plan_tier": "free",
            "entitlement_role": "tier_free",
        }
        return {
            "user": {"id": user_data["id"], "email": user_data["email"], "name": user_data["name"]},
            "active_workspace": active_ws,
            "workspaces": workspaces,
        }

    def get_user_by_id(self, user_id: str) -> Optional[Dict[str, Any]]:
        row = self._clean(self.db["users"].find_one({"id": user_id}))
        if not row:
            return None
        user_data = {
            "id": row["id"],
            "email": row["email"],
            "name": row["name"],
            "avatar_url": row.get("avatar_url"),
        }
        workspaces = self.get_user_workspaces(user_id)
        active_ws = workspaces[0] if workspaces else {
            "id": "ws_default",
            "name": "Default Workspace",
            "slug": "default",
            "role": "admin",
            "plan_tier": "free",
            "entitlement_role": "tier_free",
        }
        return {
            "user": user_data,
            "active_workspace": active_ws,
            "workspaces": workspaces,
        }

    def get_user_workspaces(self, user_id: str) -> List[Dict[str, Any]]:
        memberships = self._clean_many(self.db["workspace_members"].find({"user_id": user_id}))
        role_by_ws = {m["workspace_id"]: m.get("role", "admin") for m in memberships}
        if not role_by_ws:
            return []

        ws_docs = self._clean_many(
            self.db["workspaces"].find({"id": {"$in": list(role_by_ws.keys())}}).sort("created_at", 1)
        )
        rows: List[Dict[str, Any]] = []
        for w in ws_docs:
            plan_info = self.get_workspace_plan_and_usage(w["id"])
            rows.append({
                "id": w["id"],
                "name": w["name"],
                "slug": w["slug"],
                "role": role_by_ws.get(w["id"], "admin"),
                "plan_tier": plan_info["plan_tier"],
                "entitlement_role": plan_info["entitlement_role"],
            })
        return rows

    def create_workspace(self, name: str, user_id: str) -> Dict[str, Any]:
        from app.plans import get_plan_limits

        owned = self._clean_many(self.db["workspaces"].find({"owner_id": user_id}))
        highest_tier = "free"
        for ows in owned:
            t = self.get_workspace_plan_and_usage(ows["id"])["plan_tier"]
            if t == "max":
                highest_tier = "max"
            elif t == "pro" and highest_tier != "max":
                highest_tier = "pro"
        max_allowed = get_plan_limits(highest_tier).max_workspaces_owned
        if len(owned) >= max_allowed:
            raise ValueError(
                f"Current plan allows up to {max_allowed} owned workspace(s). Upgrade to Pro or Max to create more."
            )

        ws_slug = "".join(c for c in name.lower().replace(" ", "-") if c.isalnum() or c == "-") or "workspace"
        ws_slug = f"{ws_slug}-{uuid.uuid4().hex[:4]}"
        ws_id = f"ws_{uuid.uuid4().hex[:8]}"

        self.db["workspaces"].insert_one({
            "id": ws_id,
            "name": name,
            "slug": ws_slug,
            "owner_id": user_id,
            "voiceprints_enabled": True,
            "plan_tier": "free",
            "digest_webhook_url": None,
            "integration_mode": None,
            "github_token": None,
            "github_repo": None,
            "linear_api_key": None,
            "created_at": self._now_iso(),
        })
        self.db["workspace_members"].insert_one({
            "workspace_id": ws_id,
            "user_id": user_id,
            "role": "admin",
        })
        return {
            "id": ws_id,
            "name": name,
            "slug": ws_slug,
            "role": "admin",
            "plan_tier": "free",
            "entitlement_role": "tier_free",
        }

    def user_has_workspace_access(self, user_id: str, workspace_id: str) -> bool:
        return self.db["workspace_members"].find_one({"user_id": user_id, "workspace_id": workspace_id}) is not None

    def user_is_workspace_admin(self, user_id: str, workspace_id: str) -> bool:
        doc = self.db["workspace_members"].find_one({"user_id": user_id, "workspace_id": workspace_id})
        return bool(doc and (doc.get("role") or "").lower() in ("admin", "owner"))

    def reset_workspace_data(self, workspace_id: str) -> None:
        for tbl in (
            "conflicts",
            "open_decisions",
            "action_history",
            "action_items",
            "decisions",
            "meeting_speaker_clusters",
            "speaker_profile_sources",
            "speaker_profiles",
            "workspace_people",
            "ingest_jobs",
            "meetings",
        ):
            self.db[tbl].delete_many({"workspace_id": workspace_id})

    def seed_clear_workspace_tables(self, workspace_id: str = "ws_default") -> None:
        for tbl in ("conflicts", "open_decisions", "action_history", "action_items", "decisions", "meetings"):
            self.db[tbl].delete_many({"workspace_id": workspace_id})

    def delete_user_account(self, user_id: str) -> None:
        owned_ws_ids = [w["id"] for w in self.db["workspaces"].find({"owner_id": user_id})]
        for ws_id in owned_ws_ids:
            for tbl in (
                "conflicts",
                "open_decisions",
                "action_history",
                "action_items",
                "decisions",
                "meeting_speaker_clusters",
                "speaker_profile_sources",
                "speaker_profiles",
                "workspace_people",
                "ingest_jobs",
                "workspace_usage",
                "workspace_entitlements",
                "billing_audit_events",
                "meetings",
            ):
                self.db[tbl].delete_many({"workspace_id": ws_id})
            self.db["workspace_members"].delete_many({"workspace_id": ws_id})
            self.db["workspaces"].delete_many({"id": ws_id})
        self.db["workspace_members"].delete_many({"user_id": user_id})
        self.db["users"].delete_many({"id": user_id})

    def save_contact_submission(self, inquiry_type: str, name: str, email: str, message: str, consent_accepted: bool) -> str:
        ref_id = f"req_{uuid.uuid4().hex[:10]}"
        self.db["contact_submissions"].insert_one({
            "id": ref_id,
            "inquiry_type": inquiry_type,
            "name": name,
            "email": email.lower(),
            "message": message,
            "consent_accepted": bool(consent_accepted),
            "created_at": self._now_iso(),
        })
        return ref_id

    def log_password_reset_request(self, email: str) -> None:
        self.db["password_resets"].insert_one({
            "id": f"rst_{uuid.uuid4().hex[:10]}",
            "email": email.lower(),
            "created_at": self._now_iso(),
        })

    # --- Meetings ---
    def save_meeting(self, meeting_id: str, title: str, date: str, turns: List[Dict[str, Any]], workspace_id: str = "ws_default"):
        existing = self.db["meetings"].find_one({"id": meeting_id})
        self.db["meetings"].update_one(
            {"id": meeting_id},
            {
                "$set": {
                    "id": meeting_id,
                    "workspace_id": workspace_id,
                    "title": title,
                    "date": date,
                    "turns": turns,
                    "status": existing.get("status", "STAGED") if existing else "STAGED",
                    "created_at": existing.get("created_at") if existing else self._now_iso(),
                }
            },
            upsert=True,
        )

    def mark_meeting_status(self, meeting_id: str, status: str, workspace_id: Optional[str] = None) -> None:
        filt: Dict[str, Any] = {"id": meeting_id}
        if workspace_id:
            filt["workspace_id"] = workspace_id
        self.db["meetings"].update_one(filt, {"$set": {"status": status}})

    def get_meeting(self, meeting_id: str, workspace_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        filt: Dict[str, Any] = {"id": meeting_id}
        if workspace_id:
            filt["workspace_id"] = workspace_id
        doc = self._clean(self.db["meetings"].find_one(filt))
        if not doc:
            return None
        doc["turns"] = doc.get("turns") or []
        doc["brief"] = doc.get("brief")
        return doc

    def list_meetings(self, workspace_id: str = "ws_default") -> List[Dict[str, Any]]:
        docs = self._clean_many(
            self.db["meetings"].find({"workspace_id": workspace_id}).sort("created_at", -1)
        )
        return [
            {
                "id": d["id"],
                "workspace_id": d["workspace_id"],
                "title": d["title"],
                "date": d["date"],
                "status": d.get("status", "STAGED"),
                "created_at": d.get("created_at", ""),
            }
            for d in docs
        ]

    def delete_meeting(self, meeting_id: str, workspace_id: Optional[str] = None):
        from app.services.voiceprint_service import merge_embeddings, normalize_vector

        meeting_dec_ids = [d["id"] for d in self.db["decisions"].find({"meeting_id": meeting_id})]
        self.db["conflicts"].delete_many({
            "$or": [
                {"meeting_id": meeting_id},
                {"candidate_decision_id": {"$in": meeting_dec_ids}},
                {"historical_decision_id": {"$in": meeting_dec_ids}},
            ]
        })

        affected_profile_ids = list({
            s["profile_id"]
            for s in self.db["speaker_profile_sources"].find({"meeting_id": meeting_id})
            if s.get("profile_id")
        })
        self.db["speaker_profile_sources"].delete_many({"meeting_id": meeting_id})

        for pid in affected_profile_ids:
            remaining = self._clean_many(self.db["speaker_profile_sources"].find({"profile_id": pid}))
            if not remaining:
                self.db["speaker_profiles"].delete_many({"id": pid})
            else:
                rebuilt_emb: List[float] = []
                total_dur = 0.0
                total_cnt = 0
                for srow in remaining:
                    semb = srow.get("embedding") or []
                    sdur = max(1.0, float(srow.get("duration_sec") or 1.0))
                    scnt = max(1, int(srow.get("sample_count") or 1))
                    if not rebuilt_emb:
                        rebuilt_emb = normalize_vector(semb)
                        total_dur = sdur
                    else:
                        rebuilt_emb = merge_embeddings(rebuilt_emb, total_dur, semb, sdur)
                        total_dur += sdur
                    total_cnt += scnt
                self.db["speaker_profiles"].update_one(
                    {"id": pid},
                    {
                        "$set": {
                            "embedding": rebuilt_emb,
                            "sample_count": total_cnt,
                            "total_duration_sec": total_dur,
                            "updated_at": self._now_iso(),
                        }
                    },
                )

        for tbl in ("meeting_speaker_clusters", "open_decisions", "action_history", "action_items", "decisions"):
            self.db[tbl].delete_many({"meeting_id": meeting_id})
        filt: Dict[str, Any] = {"id": meeting_id}
        if workspace_id:
            filt["workspace_id"] = workspace_id
        self.db["meetings"].delete_many(filt)

    # --- Decisions ---
    def save_decisions(self, decisions: List[Dict[str, Any]], workspace_id: str = "ws_default"):
        for d in decisions:
            self.db["decisions"].update_one(
                {"id": d["id"]},
                {
                    "$set": {
                        "id": d["id"],
                        "workspace_id": workspace_id,
                        "meeting_id": d.get("meeting_id"),
                        "topic": d["topic"],
                        "statement": d["statement"],
                        "speaker": d["speaker"],
                        "turn_index": d["turn_index"],
                        "verbatim_quote": d["verbatim_quote"],
                        "status": d.get("status", "ACTIVE"),
                        "superseded_by_id": d.get("superseded_by_id"),
                        "embedding": d.get("embedding", []),
                        "created_at": d.get("created_at") or self._now_iso(),
                    }
                },
                upsert=True,
            )

    def get_decision(self, decision_id: str) -> Optional[Dict[str, Any]]:
        return self._clean(self.db["decisions"].find_one({"id": decision_id}))

    def get_decisions_by_meeting(self, meeting_id: str) -> List[Dict[str, Any]]:
        return self._clean_many(self.db["decisions"].find({"meeting_id": meeting_id}))

    def get_all_active_decisions(self, exclude_meeting_id: Optional[str] = None, workspace_id: str = "ws_default") -> List[Dict[str, Any]]:
        meetings_map = {
            m["id"]: m
            for m in self._clean_many(self.db["meetings"].find({"workspace_id": workspace_id}))
        }
        filt: Dict[str, Any] = {"status": "ACTIVE", "workspace_id": workspace_id}
        if exclude_meeting_id:
            filt["meeting_id"] = {"$ne": exclude_meeting_id}
        docs = self._clean_many(self.db["decisions"].find(filt))
        results: List[Dict[str, Any]] = []
        for item in docs:
            m = meetings_map.get(item.get("meeting_id"))
            if not m:
                continue
            item["meeting_title"] = m.get("title", "Meeting")
            item["meeting_date"] = m.get("date", "")
            results.append(item)
        return results

    def get_decision_ledger(self, workspace_id: str = "ws_default") -> List[Dict[str, Any]]:
        meetings_map = {
            m["id"]: m
            for m in self._clean_many(self.db["meetings"].find({"workspace_id": workspace_id}))
        }
        docs = self._clean_many(
            self.db["decisions"].find({"workspace_id": workspace_id}).sort("created_at", -1)
        )
        results: List[Dict[str, Any]] = []
        for item in docs:
            m = meetings_map.get(item.get("meeting_id"))
            if not m:
                continue
            item["meeting_title"] = m.get("title", "Meeting")
            item["meeting_date"] = m.get("date", "")
            results.append(item)
        return results

    def update_decision_status(
        self,
        decision_id: str,
        status: str,
        superseded_by_id: Optional[str] = None,
        statement: Optional[str] = None,
        embedding: Optional[List[float]] = None,
    ):
        updates: Dict[str, Any] = {"status": status, "superseded_by_id": superseded_by_id}
        if statement is not None:
            updates["statement"] = statement
        if embedding is not None:
            updates["embedding"] = embedding
        self.db["decisions"].update_one({"id": decision_id}, {"$set": updates})

    # --- Action Items & Cross-Meeting Lineage ---
    def save_action_items(self, action_items: List[Dict[str, Any]], workspace_id: str = "ws_default"):
        for a in action_items:
            doc = {
                "id": a["id"],
                "workspace_id": workspace_id,
                "meeting_id": a.get("meeting_id"),
                "task": a["task"],
                "assignee": a["assignee"],
                "deadline": a.get("deadline"),
                "priority": a.get("priority", "medium"),
                "turn_index": a.get("turn_index", 0),
                "verbatim_quote": a.get("verbatim_quote", ""),
                "is_approved": bool(a.get("is_approved", True)),
                "status": a.get("status", "RUNNING"),
                "parent_action_id": a.get("parent_action_id"),
                "closed_in_meeting_id": a.get("closed_in_meeting_id"),
                "external_issue_url": a.get("external_issue_url"),
                "created_at": a.get("created_at") or self._now_iso(),
            }
            self.db["action_items"].update_one({"id": a["id"]}, {"$set": doc}, upsert=True)

            if a.get("meeting_id") and not self.db["action_history"].find_one({"action_id": a["id"], "event_type": "CREATED"}):
                m_row = self.db["meetings"].find_one({"id": a["meeting_id"]})
                m_title = m_row.get("title", "Meeting") if m_row else "Meeting"
                m_date = m_row.get("date", "") if m_row else ""
                self.db["action_history"].insert_one({
                    "id": f"hist_{uuid.uuid4().hex[:8]}",
                    "action_id": a["id"],
                    "workspace_id": workspace_id,
                    "meeting_id": a["meeting_id"],
                    "meeting_title": m_title,
                    "meeting_date": m_date,
                    "event_type": "CREATED",
                    "assignee": a["assignee"],
                    "previous_assignee": None,
                    "change_summary": f"Initial action assigned to {a['assignee']}: {a['task']}",
                    "verbatim_quote": a.get("verbatim_quote", ""),
                    "speaker": a["assignee"],
                    "created_at": self._now_iso(),
                })

    def get_action_item(self, action_id: str) -> Optional[Dict[str, Any]]:
        doc = self._clean(self.db["action_items"].find_one({"id": action_id}))
        if not doc:
            return None
        doc["is_approved"] = bool(doc.get("is_approved", True))
        return doc

    def get_action_items_by_meeting(self, meeting_id: str) -> List[Dict[str, Any]]:
        docs = self._clean_many(self.db["action_items"].find({"meeting_id": meeting_id}))
        for d in docs:
            d["is_approved"] = bool(d.get("is_approved", True))
        return docs

    def update_action_item(self, action_id: str, updates: Dict[str, Any]):
        clean_updates = dict(updates)
        if "is_approved" in clean_updates:
            clean_updates["is_approved"] = bool(clean_updates["is_approved"])
        self.db["action_items"].update_one({"id": action_id}, {"$set": clean_updates})

    def record_action_history_event(
        self,
        action_id: str,
        meeting_id: str,
        event_type: str,
        assignee: str,
        change_summary: str,
        workspace_id: str = "ws_default",
        meeting_title: Optional[str] = None,
        meeting_date: Optional[str] = None,
        previous_assignee: Optional[str] = None,
        verbatim_quote: Optional[str] = None,
        speaker: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not meeting_title:
            m_row = self.db["meetings"].find_one({"id": meeting_id})
            if m_row:
                meeting_title = m_row.get("title", "Meeting")
                meeting_date = m_row.get("date")
            else:
                meeting_title = "Meeting"

        hist_id = f"hist_{uuid.uuid4().hex[:8]}"
        doc = {
            "id": hist_id,
            "action_id": action_id,
            "workspace_id": workspace_id,
            "meeting_id": meeting_id,
            "meeting_title": meeting_title,
            "meeting_date": meeting_date,
            "event_type": event_type,
            "assignee": assignee,
            "previous_assignee": previous_assignee,
            "change_summary": change_summary,
            "verbatim_quote": verbatim_quote,
            "speaker": speaker,
            "created_at": self._now_iso(),
        }
        self.db["action_history"].insert_one(dict(doc))
        return {k: v for k, v in doc.items() if k not in ("workspace_id", "created_at")}

    def get_action_history(self, action_id: str) -> List[Dict[str, Any]]:
        return self._clean_many(self.db["action_history"].find({"action_id": action_id}).sort("created_at", 1))

    def get_action_history_by_meeting(self, meeting_id: str) -> List[Dict[str, Any]]:
        hist = self._clean_many(self.db["action_history"].find({"meeting_id": meeting_id}).sort("created_at", 1))
        act_ids = list({h["action_id"] for h in hist if h.get("action_id")})
        act_map = {
            a["id"]: a
            for a in self._clean_many(self.db["action_items"].find({"id": {"$in": act_ids}}))
        }
        for h in hist:
            act = act_map.get(h.get("action_id"))
            h["task_title"] = act.get("task") if act else None
            h["current_status"] = act.get("status") if act else None
        return hist

    def get_actions_closed_in_meeting(self, meeting_id: str) -> List[Dict[str, Any]]:
        docs = self._clean_many(self.db["action_items"].find({"closed_in_meeting_id": meeting_id}))
        m_ids = list({d["meeting_id"] for d in docs if d.get("meeting_id")})
        m_map = {m["id"]: m for m in self._clean_many(self.db["meetings"].find({"id": {"$in": m_ids}}))}
        for d in docs:
            m = m_map.get(d.get("meeting_id"))
            d["origin_meeting_title"] = m.get("title") if m else None
            d["origin_meeting_date"] = m.get("date") if m else None
        return docs

    def get_action_lineage(self, workspace_id: str = "ws_default") -> Dict[str, Any]:
        rows = self._clean_many(
            self.db["action_items"].find({"workspace_id": workspace_id}).sort("created_at", -1)
        )
        m_map = {m["id"]: m for m in self._clean_many(self.db["meetings"].find({"workspace_id": workspace_id}))}
        hist_by_action: Dict[str, List[Dict[str, Any]]] = {}
        for h in self._clean_many(self.db["action_history"].find({"workspace_id": workspace_id}).sort("created_at", 1)):
            hist_by_action.setdefault(h["action_id"], []).append(h)

        actions: List[Dict[str, Any]] = []
        for item in rows:
            m = m_map.get(item.get("meeting_id"))
            item["origin_meeting_title"] = m.get("title") if m else None
            item["origin_meeting_date"] = m.get("date") if m else None
            item["is_approved"] = bool(item.get("is_approved", True))
            item["status"] = item.get("status") or "RUNNING"
            item["history"] = hist_by_action.get(item["id"], [])
            actions.append(item)

        total = len(actions)
        running = sum(1 for a in actions if a["status"] == "RUNNING")
        closed = sum(1 for a in actions if a["status"] == "CLOSED")
        blocked = sum(1 for a in actions if a["status"] == "BLOCKED")
        return {
            "actions": actions,
            "total_actions": total,
            "running_count": running,
            "closed_count": closed,
            "blocked_count": blocked,
        }

    def update_action_status(
        self,
        action_id: str,
        status: str,
        meeting_id: Optional[str] = None,
        note: Optional[str] = None,
        workspace_id: str = "ws_default",
    ) -> Dict[str, Any]:
        act = self._clean(self.db["action_items"].find_one({"id": action_id}))
        if not act:
            raise ValueError("Action item not found.")

        old_status = act.get("status", "RUNNING")
        closed_in = meeting_id if status == "CLOSED" else None
        self.db["action_items"].update_one(
            {"id": action_id},
            {"$set": {"status": status, "closed_in_meeting_id": closed_in}},
        )

        m_id = meeting_id or act.get("meeting_id")
        m_row = self.db["meetings"].find_one({"id": m_id})
        m_title = m_row.get("title", "Current Workspace Session") if m_row else "Current Workspace Session"
        m_date = m_row.get("date", "") if m_row else ""

        event_type = "COMPLETED" if status == "CLOSED" else ("BLOCKED" if status == "BLOCKED" else "REOPENED")
        change_summary = note or f"Status transitioned from {old_status} to {status}."

        self.db["action_history"].insert_one({
            "id": f"hist_{uuid.uuid4().hex[:8]}",
            "action_id": action_id,
            "workspace_id": workspace_id,
            "meeting_id": m_id,
            "meeting_title": m_title,
            "meeting_date": m_date,
            "event_type": event_type,
            "assignee": act["assignee"],
            "previous_assignee": None,
            "change_summary": change_summary,
            "created_at": self._now_iso(),
        })
        return {"status": "success", "action_id": action_id, "new_status": status}

    def seed_action_lineage_demo(self, workspace_id: str = "ws_default") -> Dict[str, Any]:
        m1_id = f"mtg_seq_1_{uuid.uuid4().hex[:6]}"
        m1_turns = [
            {"turn_index": 0, "speaker": "Alex", "timestamp": "00:01:10", "text": "We chose PostgreSQL for our database architecture and we are standardizing on it."},
            {"turn_index": 1, "speaker": "Sarah", "timestamp": "00:02:00", "text": "Alex, can you take ownership of defining the database schema specifications?"},
            {"turn_index": 2, "speaker": "Alex", "timestamp": "00:02:45", "text": "I will take responsibility for defining the core database schema by Friday."},
        ]
        self.save_meeting(m1_id, "Meeting 1: Database Architecture Planning", "2026-10-12", m1_turns, workspace_id=workspace_id)
        self.mark_meeting_status(m1_id, "COMMITTED", workspace_id=workspace_id)

        m2_id = f"mtg_seq_2_{uuid.uuid4().hex[:6]}"
        m2_turns = [
            {"turn_index": 0, "speaker": "Priya", "timestamp": "00:01:05", "text": "Let's review our progress on the database schema from last week."},
            {"turn_index": 1, "speaker": "Sarah", "timestamp": "00:02:20", "text": "Based on our new real-time analytics requirements, we need to redefine Alex's database schema to include JSONB columns and UUID keys."},
            {"turn_index": 2, "speaker": "Alex", "timestamp": "00:03:15", "text": "Understood, I am modifying the database schema draft to support JSONB payloads and secondary indexing."},
        ]
        self.save_meeting(m2_id, "Meeting 2: Schema Iteration & Requirements Sync", "2026-10-19", m2_turns, workspace_id=workspace_id)
        self.mark_meeting_status(m2_id, "COMMITTED", workspace_id=workspace_id)

        m3_id = f"mtg_seq_3_{uuid.uuid4().hex[:6]}"
        m3_turns = [
            {"turn_index": 0, "speaker": "Alex", "timestamp": "00:01:30", "text": "Defining the core database schema is officially complete and passed all architectural reviews."},
            {"turn_index": 1, "speaker": "Priya", "timestamp": "00:02:10", "text": "Great work Alex! Now that the schema is locked, Bobby, please take the approved schema and implement it in our PostgreSQL backend microservice."},
            {"turn_index": 2, "speaker": "Bobby", "timestamp": "00:02:50", "text": "I will implement the database schema in the PostgreSQL backend by next Tuesday."},
        ]
        self.save_meeting(m3_id, "Meeting 3: Database Sign-off & Implementation Handoff", "2026-10-26", m3_turns, workspace_id=workspace_id)
        self.mark_meeting_status(m3_id, "COMMITTED", workspace_id=workspace_id)

        act1_id = f"act_schema_alex_{uuid.uuid4().hex[:6]}"
        self.db["action_items"].update_one(
            {"id": act1_id},
            {
                "$set": {
                    "id": act1_id,
                    "workspace_id": workspace_id,
                    "meeting_id": m1_id,
                    "task": "Define core database schema",
                    "assignee": "Alex",
                    "deadline": "2026-10-16",
                    "priority": "high",
                    "turn_index": 2,
                    "verbatim_quote": "I will take responsibility for defining the core database schema by Friday.",
                    "is_approved": True,
                    "status": "CLOSED",
                    "closed_in_meeting_id": m3_id,
                    "external_issue_url": "https://linear.app/syncstate/issue/SYN-101",
                    "created_at": self._now_iso(),
                }
            },
            upsert=True,
        )

        self.db["action_history"].insert_many([
            {
                "id": f"h1_{uuid.uuid4().hex[:6]}",
                "action_id": act1_id,
                "workspace_id": workspace_id,
                "meeting_id": m1_id,
                "meeting_title": "Meeting 1: Database Architecture Planning",
                "meeting_date": "2026-10-12",
                "event_type": "CREATED",
                "assignee": "Alex",
                "change_summary": "Initial deliverable assigned to Alex: Define core database schema",
                "verbatim_quote": "I will take responsibility for defining the core database schema by Friday.",
                "speaker": "Alex",
                "created_at": self._now_iso(),
            },
            {
                "id": f"h2_{uuid.uuid4().hex[:6]}",
                "action_id": act1_id,
                "workspace_id": workspace_id,
                "meeting_id": m2_id,
                "meeting_title": "Meeting 2: Schema Iteration & Requirements Sync",
                "meeting_date": "2026-10-19",
                "event_type": "MODIFIED",
                "assignee": "Alex",
                "change_summary": "Redefined schema based on new requirements: added JSONB columns & UUID keys.",
                "verbatim_quote": "Understood, I am modifying the database schema draft to support JSONB payloads and secondary indexing.",
                "speaker": "Alex",
                "created_at": self._now_iso(),
            },
            {
                "id": f"h3_{uuid.uuid4().hex[:6]}",
                "action_id": act1_id,
                "workspace_id": workspace_id,
                "meeting_id": m3_id,
                "meeting_title": "Meeting 3: Database Sign-off & Implementation Handoff",
                "meeting_date": "2026-10-26",
                "event_type": "COMPLETED",
                "assignee": "Alex",
                "change_summary": "Defining schema is complete and officially signed off by tech leads.",
                "verbatim_quote": "Defining the core database schema is officially complete and passed all architectural reviews.",
                "speaker": "Alex",
                "created_at": self._now_iso(),
            },
        ])

        act2_id = f"act_impl_bobby_{uuid.uuid4().hex[:6]}"
        self.db["action_items"].update_one(
            {"id": act2_id},
            {
                "$set": {
                    "id": act2_id,
                    "workspace_id": workspace_id,
                    "meeting_id": m3_id,
                    "task": "Implement database schema in PostgreSQL backend",
                    "assignee": "Bobby",
                    "deadline": "2026-11-03",
                    "priority": "urgent",
                    "turn_index": 2,
                    "verbatim_quote": "I will implement the database schema in the PostgreSQL backend by next Tuesday.",
                    "is_approved": True,
                    "status": "RUNNING",
                    "parent_action_id": act1_id,
                    "external_issue_url": "https://linear.app/syncstate/issue/SYN-102",
                    "created_at": self._now_iso(),
                }
            },
            upsert=True,
        )
        self.db["action_history"].insert_one({
            "id": f"h4_{uuid.uuid4().hex[:6]}",
            "action_id": act2_id,
            "workspace_id": workspace_id,
            "meeting_id": m3_id,
            "meeting_title": "Meeting 3: Database Sign-off & Implementation Handoff",
            "meeting_date": "2026-10-26",
            "event_type": "HANDED_OFF",
            "assignee": "Bobby",
            "previous_assignee": "Alex",
            "change_summary": "Follow-up implementation assigned to Bobby after Alex completed schema design.",
            "verbatim_quote": "I will implement the database schema in the PostgreSQL backend by next Tuesday.",
            "speaker": "Bobby",
            "created_at": self._now_iso(),
        })

        return {
            "status": "success",
            "message": "Seeded 3-Meeting Action Lineage Journey (Meeting 1 -> Meeting 2 -> Meeting 3)",
            "action_completed": act1_id,
            "action_followup": act2_id,
            "meetings": [m1_id, m2_id, m3_id],
        }

    def get_all_active_tasks(self, workspace_id: str = "ws_default") -> List[Dict[str, Any]]:
        m_map = {m["id"]: m for m in self._clean_many(self.db["meetings"].find({"workspace_id": workspace_id}))}
        rows = self._clean_many(
            self.db["action_items"].find({
                "workspace_id": workspace_id,
                "status": {"$ne": "CLOSED"},
            }).sort("deadline", 1)
        )
        results: List[Dict[str, Any]] = []
        for r in rows:
            m = m_map.get(r.get("meeting_id"))
            if not m:
                continue
            r["meeting_title"] = m.get("title", "Meeting")
            r["is_approved"] = bool(r.get("is_approved", True))
            results.append(r)
        return results

    # --- Conflicts ---
    def save_conflicts(self, conflicts: List[Dict[str, Any]], workspace_id: str = "ws_default"):
        for c in conflicts:
            self.db["conflicts"].update_one(
                {"id": c["id"]},
                {
                    "$set": {
                        "id": c["id"],
                        "workspace_id": workspace_id,
                        "meeting_id": c.get("meeting_id"),
                        "candidate_decision_id": c["candidate_decision_id"],
                        "historical_decision_id": c["historical_decision_id"],
                        "historical_meeting_title": c["historical_meeting_title"],
                        "historical_statement": c["historical_statement"],
                        "historical_quote": c["historical_quote"],
                        "candidate_quote": c["candidate_quote"],
                        "conflict_type": c["conflict_type"],
                        "reasoning": c["reasoning"],
                        "confidence": c["confidence"],
                        "resolved": bool(c.get("resolved", False)),
                        "resolution_choice": c.get("resolution_choice"),
                        "candidate_statement": c.get("candidate_statement"),
                        "owner_note": c.get("owner_note"),
                        "created_at": c.get("created_at") or self._now_iso(),
                    }
                },
                upsert=True,
            )

    def get_conflict(self, conflict_id: str) -> Optional[Dict[str, Any]]:
        doc = self._clean(self.db["conflicts"].find_one({"id": conflict_id}))
        if not doc:
            return None
        doc["resolved"] = bool(doc.get("resolved", False))
        return doc

    def get_conflicts_by_meeting(self, meeting_id: str) -> List[Dict[str, Any]]:
        rows = self._clean_many(self.db["conflicts"].find({"meeting_id": meeting_id}))
        for r in rows:
            r["resolved"] = bool(r.get("resolved", False))
        return rows

    def resolve_conflict(self, conflict_id: str, choice: str, candidate_quote: Optional[str] = None, candidate_statement: Optional[str] = None):
        updates: Dict[str, Any] = {"resolved": True, "resolution_choice": choice}
        if candidate_quote is not None:
            updates["candidate_quote"] = candidate_quote
        if candidate_statement is not None:
            updates["candidate_statement"] = candidate_statement
        self.db["conflicts"].update_one({"id": conflict_id}, {"$set": updates})

    def replace_meeting_action_conflicts(
        self,
        meeting_id: str,
        workspace_id: str,
        new_conflicts: List[Dict[str, Any]],
    ) -> None:
        self.db["conflicts"].delete_many({
            "meeting_id": meeting_id,
            "workspace_id": workspace_id,
            "conflict_type": {"$in": ["DEPENDENCY_DEADLOCK", "OWNER_DISPUTE"]},
            "resolved": False,
        })
        if new_conflicts:
            self.save_conflicts(new_conflicts, workspace_id=workspace_id)

    # --- Speaker Voiceprints & Acoustic Diarization Clusters ---
    def get_speaker_profiles(self, workspace_id: str = "ws_default") -> List[Dict[str, Any]]:
        rows = self._clean_many(
            self.db["speaker_profiles"].find({"workspace_id": workspace_id}).sort("name", 1)
        )
        for d in rows:
            d["embedding"] = d.get("embedding") or []
        return rows

    def upsert_speaker_profile(
        self,
        workspace_id: str,
        name: str,
        embedding: List[float],
        duration_sec: float = 0.0,
        sample_count: int = 1,
        source_meeting_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        from app.services.voiceprint_service import merge_embeddings, normalize_vector

        clean_name = name.strip()
        norm_emb = normalize_vector(embedding)
        existing = self._clean(
            self.db["speaker_profiles"].find_one({
                "workspace_id": workspace_id,
                "name": {"$regex": f"^{re.escape(clean_name)}$", "$options": "i"},
            })
        )
        if existing:
            profile_id = existing["id"]
            if source_meeting_id:
                self.db["speaker_profile_sources"].update_one(
                    {"profile_id": profile_id, "meeting_id": source_meeting_id},
                    {
                        "$set": {
                            "profile_id": profile_id,
                            "workspace_id": workspace_id,
                            "meeting_id": source_meeting_id,
                            "embedding": norm_emb,
                            "sample_count": max(1, sample_count),
                            "duration_sec": max(0.0, duration_sec),
                            "created_at": self._now_iso(),
                        },
                        "$setOnInsert": {"id": f"sps_{uuid.uuid4().hex[:10]}"},
                    },
                    upsert=True,
                )
                sources = self._clean_many(self.db["speaker_profile_sources"].find({"profile_id": profile_id}))
                merged: List[float] = []
                new_dur = 0.0
                new_samples = 0
                for srow in sources:
                    semb = srow.get("embedding") or []
                    sdur = max(1.0, float(srow.get("duration_sec") or 1.0))
                    scnt = max(1, int(srow.get("sample_count") or 1))
                    if not merged:
                        merged = normalize_vector(semb)
                        new_dur = sdur
                    else:
                        merged = merge_embeddings(merged, new_dur, semb, sdur)
                        new_dur += sdur
                    new_samples += scnt
            else:
                old_emb = existing.get("embedding") or []
                old_dur = float(existing.get("total_duration_sec") or 1.0)
                merged = merge_embeddings(old_emb, old_dur, norm_emb, max(1.0, duration_sec))
                new_samples = int(existing.get("sample_count") or 0) + max(1, sample_count)
                new_dur = old_dur + max(0.0, duration_sec)

            self.db["speaker_profiles"].update_one(
                {"id": profile_id},
                {
                    "$set": {
                        "name": clean_name,
                        "embedding": merged,
                        "sample_count": new_samples,
                        "total_duration_sec": new_dur,
                        "updated_at": self._now_iso(),
                    }
                },
            )
        else:
            profile_id = f"spk_{uuid.uuid4().hex[:10]}"
            self.db["speaker_profiles"].insert_one({
                "id": profile_id,
                "workspace_id": workspace_id,
                "name": clean_name,
                "embedding": norm_emb,
                "sample_count": max(1, sample_count),
                "total_duration_sec": max(0.0, duration_sec),
                "created_at": self._now_iso(),
                "updated_at": self._now_iso(),
            })
            if source_meeting_id:
                self.db["speaker_profile_sources"].insert_one({
                    "id": f"sps_{uuid.uuid4().hex[:10]}",
                    "profile_id": profile_id,
                    "workspace_id": workspace_id,
                    "meeting_id": source_meeting_id,
                    "embedding": norm_emb,
                    "sample_count": max(1, sample_count),
                    "duration_sec": max(0.0, duration_sec),
                    "created_at": self._now_iso(),
                })
        return {"id": profile_id, "workspace_id": workspace_id, "name": clean_name}

    def delete_speaker_profile(self, workspace_id: str, profile_id: str) -> bool:
        self.db["speaker_profile_sources"].delete_many({"profile_id": profile_id, "workspace_id": workspace_id})
        res = self.db["speaker_profiles"].delete_one({"id": profile_id, "workspace_id": workspace_id})
        return res.deleted_count > 0

    def save_meeting_speaker_clusters(
        self,
        meeting_id: str,
        workspace_id: str,
        clusters: Dict[str, Dict[str, Any]],
    ):
        self.db["meeting_speaker_clusters"].delete_many({"meeting_id": meeting_id})
        docs = [
            {
                "id": f"mcl_{uuid.uuid4().hex[:10]}",
                "meeting_id": meeting_id,
                "workspace_id": workspace_id,
                "speaker_label": label,
                "embedding": info.get("embedding", []),
                "sample_count": int(info.get("sample_count", 1)),
                "total_duration_sec": float(info.get("total_duration_sec", 0.0)),
                "matched_profile_name": info.get("matched_profile_name"),
                "confidence": float(info.get("confidence", 0.0)),
                "created_at": self._now_iso(),
            }
            for label, info in clusters.items()
        ]
        if docs:
            self.db["meeting_speaker_clusters"].insert_many(docs)

    def get_meeting_speaker_clusters(self, meeting_id: str, workspace_id: str = "ws_default") -> List[Dict[str, Any]]:
        rows = self._clean_many(
            self.db["meeting_speaker_clusters"].find({"meeting_id": meeting_id, "workspace_id": workspace_id}).sort("speaker_label", 1)
        )
        for r in rows:
            r["embedding"] = r.get("embedding") or []
        return rows

    def rename_meeting_speaker(
        self,
        meeting_id: str,
        workspace_id: str,
        old_speaker: str,
        new_speaker: str,
    ) -> Optional[Dict[str, Any]]:
        from app.services.voiceprint_service import merge_embeddings

        old_clean = old_speaker.strip()
        new_clean = new_speaker.strip()
        m_row = self.get_meeting(meeting_id, workspace_id=workspace_id)
        if not m_row:
            return None

        turns = m_row.get("turns") or []
        for t in turns:
            spk = (t.get("speaker") or "").strip()
            if spk == old_clean or spk.split("(")[0].strip() == old_clean:
                t["speaker"] = new_clean
        self.db["meetings"].update_one(
            {"id": meeting_id, "workspace_id": workspace_id},
            {"$set": {"turns": turns}},
        )

        match_regex = f"^(?:{re.escape(old_clean)}|{re.escape(old_clean)} \\(.*)$"
        self.db["decisions"].update_many(
            {"meeting_id": meeting_id, "workspace_id": workspace_id, "speaker": {"$regex": match_regex}},
            {"$set": {"speaker": new_clean}},
        )
        self.db["action_items"].update_many(
            {"meeting_id": meeting_id, "workspace_id": workspace_id, "assignee": {"$regex": match_regex}},
            {"$set": {"assignee": new_clean}},
        )
        self.db["action_history"].update_many(
            {"meeting_id": meeting_id, "workspace_id": workspace_id, "speaker": {"$regex": match_regex}},
            {"$set": {"speaker": new_clean}},
        )
        self.db["action_history"].update_many(
            {"meeting_id": meeting_id, "workspace_id": workspace_id, "assignee": {"$regex": match_regex}},
            {"$set": {"assignee": new_clean}},
        )

        cluster_row = self._clean(
            self.db["meeting_speaker_clusters"].find_one({
                "meeting_id": meeting_id,
                "workspace_id": workspace_id,
                "speaker_label": old_clean,
            })
        )
        if not cluster_row:
            return None

        old_emb = cluster_row.get("embedding") or []
        old_cnt = int(cluster_row.get("sample_count") or 1)
        old_dur = float(cluster_row.get("total_duration_sec") or 0.0)
        cluster_info = {
            "embedding": old_emb,
            "sample_count": old_cnt,
            "total_duration_sec": old_dur,
        }

        target_row = self._clean(
            self.db["meeting_speaker_clusters"].find_one({
                "meeting_id": meeting_id,
                "workspace_id": workspace_id,
                "speaker_label": {"$regex": f"^{re.escape(new_clean)}$", "$options": "i"},
                "id": {"$ne": cluster_row["id"]},
            })
        )
        if target_row:
            t_emb = target_row.get("embedding") or []
            t_dur = float(target_row.get("total_duration_sec") or 1.0)
            merged_emb = merge_embeddings(t_emb, t_dur, old_emb, max(1.0, old_dur))
            self.db["meeting_speaker_clusters"].update_one(
                {"id": target_row["id"]},
                {
                    "$set": {
                        "speaker_label": new_clean,
                        "embedding": merged_emb,
                        "sample_count": int(target_row.get("sample_count") or 0) + old_cnt,
                        "total_duration_sec": t_dur + old_dur,
                        "matched_profile_name": new_clean,
                    }
                },
            )
            self.db["meeting_speaker_clusters"].delete_one({"id": cluster_row["id"]})
        else:
            self.db["meeting_speaker_clusters"].update_one(
                {"id": cluster_row["id"]},
                {"$set": {"speaker_label": new_clean, "matched_profile_name": new_clean}},
            )
        return cluster_info

    # --- Workspace Biometric Policy & Async Ingest Jobs ---
    def get_workspace_biometric_policy(self, workspace_id: str) -> bool:
        row = self.db["workspaces"].find_one({"id": workspace_id})
        if not row or row.get("voiceprints_enabled") is None:
            return True
        return bool(row["voiceprints_enabled"])

    def set_workspace_biometric_policy(self, workspace_id: str, enabled: bool, purge_existing: bool = False) -> None:
        self.db["workspaces"].update_one({"id": workspace_id}, {"$set": {"voiceprints_enabled": bool(enabled)}})
        if not enabled and purge_existing:
            self.db["speaker_profile_sources"].delete_many({"workspace_id": workspace_id})
            self.db["speaker_profiles"].delete_many({"workspace_id": workspace_id})

    def create_ingest_job(self, job_id: str, workspace_id: str, stage: str = "Queued for audio processing") -> None:
        now = self._now_iso()
        self.db["ingest_jobs"].insert_one({
            "id": job_id,
            "workspace_id": workspace_id,
            "status": "queued",
            "progress_pct": 5,
            "stage": stage,
            "meeting_id": None,
            "error": None,
            "created_at": now,
            "updated_at": now,
        })

    def update_ingest_job(
        self,
        job_id: str,
        status: str,
        progress_pct: int,
        stage: str,
        meeting_id: Optional[str] = None,
        error: Optional[str] = None,
    ) -> None:
        updates: Dict[str, Any] = {
            "status": status,
            "progress_pct": progress_pct,
            "stage": stage,
            "error": error,
            "updated_at": self._now_iso(),
        }
        if meeting_id is not None:
            updates["meeting_id"] = meeting_id
        self.db["ingest_jobs"].update_one({"id": job_id}, {"$set": updates})

    def get_ingest_job(self, job_id: str, workspace_id: str) -> Optional[Dict[str, Any]]:
        row = self._clean(self.db["ingest_jobs"].find_one({"id": job_id, "workspace_id": workspace_id}))
        if not row:
            return None
        return {
            "id": row["id"],
            "workspace_id": row["workspace_id"],
            "status": row["status"],
            "progress_pct": row["progress_pct"],
            "stage": row["stage"],
            "meeting_id": row.get("meeting_id"),
            "error": row.get("error"),
        }

    # --- Signed Role Entitlements, Quotas & Billing Audit ---
    def _current_month_key(self) -> str:
        return datetime.utcnow().strftime("%Y-%m")

    def workspace_exists(self, workspace_id: str) -> bool:
        return self.db["workspaces"].find_one({"id": workspace_id}) is not None

    def get_workspace_plan_and_usage(self, workspace_id: str) -> Dict[str, Any]:
        from app.plans import get_plan_limits
        from app.security import verify_workspace_entitlement_sig

        month_key = self._current_month_key()
        ws_row = self.db["workspaces"].find_one({"id": workspace_id})
        raw_ws_tier = (ws_row.get("plan_tier") if ws_row and ws_row.get("plan_tier") else "free").lower()
        webhook_url = ws_row.get("digest_webhook_url") if ws_row else None

        ent = self.db["workspace_entitlements"].find_one({"workspace_id": workspace_id})

        effective_tier = "free"
        entitlement_status = "free"
        billing_provider = "free"
        expires_at = None

        if ent and (ent.get("plan_tier") or "free").lower() in ("pro", "max"):
            cand_tier = (ent.get("plan_tier") or "free").lower()
            cand_role = ent.get("entitlement_role") or get_plan_limits(cand_tier).role
            sub_id = ent.get("external_subscription_id") or ""
            exp_str = ent.get("expires_at") or ""
            sig = ent.get("entitlement_sig") or ""
            billing_provider = ent.get("billing_provider") or "stripe"
            expires_at = exp_str or None

            sig_ok = (
                ent.get("status") == "active"
                and raw_ws_tier == cand_tier
                and verify_workspace_entitlement_sig(
                    workspace_id=workspace_id,
                    plan_tier=cand_tier,
                    entitlement_role=cand_role,
                    subscription_id=sub_id,
                    expires_at=exp_str,
                    signature=sig,
                )
            )
            if not sig_ok:
                effective_tier = "free"
                entitlement_status = "invalid_signature"
            elif exp_str:
                try:
                    exp_dt = datetime.fromisoformat(exp_str.replace("Z", "+00:00"))
                    now_dt = datetime.now(exp_dt.tzinfo) if exp_dt.tzinfo else datetime.utcnow()
                    if exp_dt <= now_dt:
                        effective_tier = "free"
                        entitlement_status = "expired"
                    else:
                        effective_tier = cand_tier
                        entitlement_status = "active"
                except Exception:
                    effective_tier = "free"
                    entitlement_status = "expired"
            else:
                effective_tier = cand_tier
                entitlement_status = "active"
        elif raw_ws_tier in ("pro", "max"):
            effective_tier = "free"
            entitlement_status = "invalid_signature"

        u_row = self.db["workspace_usage"].find_one({"workspace_id": workspace_id, "month_key": month_key})
        audio_sec = float(u_row["audio_seconds_used"]) if u_row else 0.0
        meetings_cnt = int(u_row["meetings_count"]) if u_row else 0
        vp_cnt = int(self.db["speaker_profiles"].count_documents({"workspace_id": workspace_id}))

        limits = get_plan_limits(effective_tier)
        return {
            "workspace_id": workspace_id,
            "plan_tier": limits.tier,
            "entitlement_role": limits.role,
            "entitlement_status": entitlement_status,
            "billing_provider": billing_provider,
            "expires_at": expires_at,
            "audio_seconds_used": audio_sec,
            "audio_minutes_used_this_month": round(audio_sec / 60.0, 2),
            "meetings_this_month": meetings_cnt,
            "voiceprints_used": vp_cnt,
            "digest_webhook_url": webhook_url,
        }

    def grant_workspace_entitlement(
        self,
        workspace_id: str,
        plan_tier: str,
        actor: str,
        billing_provider: str = "free",
        subscription_id: str = "",
        expires_at: str = "",
        event_id: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        from app.plans import get_plan_limits
        from app.security import sign_workspace_entitlement

        limits = get_plan_limits(plan_tier)
        clean_tier = limits.tier
        role = limits.role
        sub_val = (subscription_id or "").strip()
        exp_val = (expires_at or "").strip()
        sig = sign_workspace_entitlement(workspace_id, clean_tier, role, sub_val, exp_val)
        evt = event_id or f"evt_{uuid.uuid4().hex[:12]}"

        if event_id and self.db["billing_audit_events"].find_one({"event_id": event_id}):
            return {"duplicate": True, "workspace_id": workspace_id, "plan_tier": clean_tier}

        prev_row = self.db["workspaces"].find_one({"id": workspace_id})
        if not prev_row:
            raise ValueError(f"Workspace '{workspace_id}' not found.")
        prev_tier = (prev_row.get("plan_tier") or "free").lower()

        self.db["workspaces"].update_one({"id": workspace_id}, {"$set": {"plan_tier": clean_tier}})
        self.db["workspace_entitlements"].update_one(
            {"workspace_id": workspace_id},
            {
                "$set": {
                    "workspace_id": workspace_id,
                    "plan_tier": clean_tier,
                    "entitlement_role": role,
                    "billing_provider": billing_provider,
                    "external_subscription_id": sub_val,
                    "status": "active",
                    "expires_at": exp_val,
                    "entitlement_sig": sig,
                    "granted_by": actor,
                    "updated_at": self._now_iso(),
                }
            },
            upsert=True,
        )
        self.db["billing_audit_events"].insert_one({
            "event_id": evt,
            "workspace_id": workspace_id,
            "action": f"set_tier_{clean_tier}",
            "from_tier": prev_tier,
            "to_tier": clean_tier,
            "actor": actor,
            "metadata_json": json.dumps(metadata or {}),
            "created_at": self._now_iso(),
        })
        return {"duplicate": False, "workspace_id": workspace_id, "plan_tier": clean_tier, "entitlement_role": role}

    def downgrade_workspace_to_free(self, workspace_id: str, actor: str, reason: str = "user_downgrade") -> Dict[str, Any]:
        return self.grant_workspace_entitlement(
            workspace_id=workspace_id,
            plan_tier="free",
            actor=actor,
            billing_provider="free",
            subscription_id="",
            expires_at="",
            metadata={"reason": reason},
        )

    def get_workspace_credentials(self, workspace_id: str) -> Dict[str, Any]:
        row = self.db["workspaces"].find_one({"id": workspace_id})
        if not row:
            return {
                "digest_webhook_url": None,
                "integration_mode": None,
                "github_token": None,
                "github_repo": None,
                "linear_api_key": None,
            }
        return {
            "digest_webhook_url": row.get("digest_webhook_url"),
            "integration_mode": row.get("integration_mode"),
            "github_token": row.get("github_token"),
            "github_repo": row.get("github_repo"),
            "linear_api_key": row.get("linear_api_key"),
        }

    def set_workspace_credentials(
        self,
        workspace_id: str,
        digest_webhook_url: Optional[str] = None,
        integration_mode: Optional[str] = None,
        github_token: Optional[str] = None,
        github_repo: Optional[str] = None,
        linear_api_key: Optional[str] = None,
    ) -> None:
        updates: Dict[str, Any] = {}
        if digest_webhook_url is not None:
            updates["digest_webhook_url"] = digest_webhook_url.strip() or None
        if integration_mode is not None:
            updates["integration_mode"] = integration_mode.strip().lower() or None
        if github_token is not None:
            updates["github_token"] = github_token.strip() or None
        if github_repo is not None:
            updates["github_repo"] = github_repo.strip() or None
        if linear_api_key is not None:
            updates["linear_api_key"] = linear_api_key.strip() or None
        if updates:
            self.db["workspaces"].update_one({"id": workspace_id}, {"$set": updates})

    def record_workspace_usage(self, workspace_id: str, audio_seconds: float = 0.0, meetings_delta: int = 0) -> None:
        month_key = self._current_month_key()
        sec = max(0.0, float(audio_seconds))
        m_inc = max(0, int(meetings_delta))
        self.db["workspace_usage"].update_one(
            {"workspace_id": workspace_id, "month_key": month_key},
            {
                "$setOnInsert": {"workspace_id": workspace_id, "month_key": month_key},
                "$inc": {"audio_seconds_used": sec, "meetings_count": m_inc},
            },
            upsert=True,
        )

    # --- Open Decisions & Structured Meeting Brief ---
    def save_meeting_brief(self, meeting_id: str, brief: Dict[str, Any], workspace_id: str = "ws_default") -> None:
        self.db["meetings"].update_one(
            {"id": meeting_id, "workspace_id": workspace_id},
            {"$set": {"brief": brief}},
        )

    def save_open_decisions(self, open_decisions: List[Dict[str, Any]], workspace_id: str = "ws_default") -> None:
        for od in open_decisions:
            self.db["open_decisions"].update_one(
                {"id": od["id"]},
                {
                    "$set": {
                        "id": od["id"],
                        "workspace_id": workspace_id,
                        "meeting_id": od["meeting_id"],
                        "question": od["question"],
                        "topic": od.get("topic", "Operations & Strategy"),
                        "options_discussed": list(od.get("options_discussed") or []),
                        "raised_by": od.get("raised_by", "Team Member"),
                        "suggested_owner": od.get("suggested_owner"),
                        "urgency": od.get("urgency", "medium"),
                        "turn_index": int(od.get("turn_index", 0)),
                        "verbatim_quote": od.get("verbatim_quote", ""),
                        "status": od.get("status", "OPEN"),
                        "resolved_decision_id": od.get("resolved_decision_id"),
                        "created_at": od.get("created_at") or self._now_iso(),
                    }
                },
                upsert=True,
            )

    def get_open_decisions_by_meeting(self, meeting_id: str) -> List[Dict[str, Any]]:
        rows = self._clean_many(
            self.db["open_decisions"].find({"meeting_id": meeting_id}).sort("turn_index", 1)
        )
        for d in rows:
            d["options_discussed"] = list(d.get("options_discussed") or [])
        return rows

    def get_open_decision(self, open_decision_id: str) -> Optional[Dict[str, Any]]:
        d = self._clean(self.db["open_decisions"].find_one({"id": open_decision_id}))
        if not d:
            return None
        d["options_discussed"] = list(d.get("options_discussed") or [])
        return d

    def resolve_open_decision(
        self,
        open_decision_id: str,
        status: str,
        resolved_decision_id: Optional[str] = None,
    ) -> None:
        self.db["open_decisions"].update_one(
            {"id": open_decision_id},
            {"$set": {"status": status, "resolved_decision_id": resolved_decision_id}},
        )

    # --- People, Roles & Domain Ownership ---
    @staticmethod
    def parse_speaker_identity(raw_speaker: str) -> tuple[str, Optional[str]]:
        clean = (raw_speaker or "").strip()
        if not clean:
            return "", None
        if "(" in clean and clean.endswith(")"):
            idx = clean.rfind("(")
            name = clean[:idx].strip()
            role = clean[idx + 1 : -1].strip()
            return name, (role or None)
        return clean, None

    @staticmethod
    def _is_placeholder_person(name: str) -> bool:
        low = (name or "").strip().lower()
        if not low or low in {"speaker", "unknown", "engineering", "team", "team member", "participant", "user", "guest", "meeting audio"}:
            return True
        if low.startswith("speaker ") or low.startswith("participant "):
            return True
        return False

    @staticmethod
    def _infer_authority_from_role(role: Optional[str]) -> str:
        r = (role or "").lower()
        if any(k in r for k in ("lead", "architect", "manager", "director", "head", "principal", "vp", "cto", "founder")):
            return "lead"
        if any(k in r for k in ("owner", "senior", "staff")):
            return "owner"
        return "member"

    def upsert_person_profile(
        self,
        workspace_id: str,
        name: str,
        role: Optional[str] = None,
        domains: Optional[List[str]] = None,
        authority_level: Optional[str] = None,
        meeting_id: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        clean_name, parsed_role = self.parse_speaker_identity(name)
        if self._is_placeholder_person(clean_name):
            return None

        effective_role = (role or parsed_role or "").strip()
        incoming_domains = [d.strip() for d in (domains or []) if isinstance(d, str) and d.strip()]

        existing = self._clean(
            self.db["workspace_people"].find_one({
                "workspace_id": workspace_id,
                "name": {"$regex": f"^{re.escape(clean_name)}$", "$options": "i"},
            })
        )
        if existing:
            merged_domains = list(existing.get("owned_domains") or [])
            seen_lower = {d.lower() for d in merged_domains}
            for d in incoming_domains:
                if d.lower() not in seen_lower:
                    merged_domains.append(d)
                    seen_lower.add(d.lower())

            final_role = (
                effective_role
                if (effective_role and (existing.get("role") in ("", "Contributor") or len(effective_role) >= len(existing.get("role", ""))))
                else existing.get("role", "Contributor")
            )
            final_auth = authority_level or (
                self._infer_authority_from_role(final_role)
                if effective_role and existing.get("authority_level") == "member"
                else existing.get("authority_level", "member")
            )
            upd: Dict[str, Any] = {
                "role": final_role or "Contributor",
                "authority_level": final_auth,
                "owned_domains": merged_domains,
                "updated_at": self._now_iso(),
            }
            if meeting_id is not None:
                upd["last_seen_meeting_id"] = meeting_id
            self.db["workspace_people"].update_one({"id": existing["id"]}, {"$set": upd})
            return {
                "id": existing["id"],
                "workspace_id": workspace_id,
                "name": existing["name"],
                "role": final_role or "Contributor",
                "authority_level": final_auth,
                "owned_domains": merged_domains,
                "last_seen_meeting_id": meeting_id or existing.get("last_seen_meeting_id"),
            }

        pid = f"ppl_{uuid.uuid4().hex[:8]}"
        final_role = effective_role or "Contributor"
        final_auth = authority_level or self._infer_authority_from_role(final_role)
        self.db["workspace_people"].insert_one({
            "id": pid,
            "workspace_id": workspace_id,
            "name": clean_name,
            "role": final_role,
            "authority_level": final_auth,
            "owned_domains": incoming_domains,
            "last_seen_meeting_id": meeting_id,
            "created_at": self._now_iso(),
            "updated_at": self._now_iso(),
        })
        return {
            "id": pid,
            "workspace_id": workspace_id,
            "name": clean_name,
            "role": final_role,
            "authority_level": final_auth,
            "owned_domains": incoming_domains,
            "last_seen_meeting_id": meeting_id,
        }

    def get_workspace_people(self, workspace_id: str = "ws_default") -> List[Dict[str, Any]]:
        people_rows = self._clean_many(
            self.db["workspace_people"].find({"workspace_id": workspace_id}).sort("name", 1)
        )
        decision_speakers = [
            d.get("speaker", "")
            for d in self.db["decisions"].find({"workspace_id": workspace_id, "status": "ACTIVE"})
        ]
        action_rows = list(self.db["action_items"].find({"workspace_id": workspace_id}))
        voiceprint_names = {
            (sp.get("name") or "").strip().lower()
            for sp in self.db["speaker_profiles"].find({"workspace_id": workspace_id})
        }

        results: List[Dict[str, Any]] = []
        for p in people_rows:
            pname = p["name"].strip()
            pname_low = pname.lower()
            dec_count = sum(
                1 for s in decision_speakers
                if self.parse_speaker_identity(s)[0].lower() == pname_low
            )
            running = sum(
                1 for a in action_rows
                if self.parse_speaker_identity(a.get("assignee", ""))[0].lower() == pname_low and (a.get("status") or "RUNNING") == "RUNNING"
            )
            closed = sum(
                1 for a in action_rows
                if self.parse_speaker_identity(a.get("assignee", ""))[0].lower() == pname_low and a.get("status") == "CLOSED"
            )
            blocked = sum(
                1 for a in action_rows
                if self.parse_speaker_identity(a.get("assignee", ""))[0].lower() == pname_low and a.get("status") == "BLOCKED"
            )
            results.append({
                "id": p["id"],
                "workspace_id": p["workspace_id"],
                "name": pname,
                "role": p.get("role", "Contributor"),
                "authority_level": p.get("authority_level", "member"),
                "owned_domains": list(p.get("owned_domains") or []),
                "voiceprint_enrolled": pname_low in voiceprint_names,
                "decisions_count": dec_count,
                "running_tasks_count": running,
                "closed_tasks_count": closed,
                "blocked_tasks_count": blocked,
                "last_seen_meeting_id": p.get("last_seen_meeting_id"),
                "updated_at": p.get("updated_at"),
            })
        return results

    def update_person_profile(
        self,
        workspace_id: str,
        person_id: str,
        role: Optional[str] = None,
        owned_domains: Optional[List[str]] = None,
        authority_level: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        row = self._clean(self.db["workspace_people"].find_one({"id": person_id, "workspace_id": workspace_id}))
        if not row:
            return None
        new_role = role.strip() if (role is not None and role.strip()) else row.get("role", "Contributor")
        new_auth = authority_level or row.get("authority_level", "member")
        new_domains = (
            [d.strip() for d in owned_domains if d.strip()]
            if owned_domains is not None
            else list(row.get("owned_domains") or [])
        )
        self.db["workspace_people"].update_one(
            {"id": person_id, "workspace_id": workspace_id},
            {"$set": {"role": new_role, "authority_level": new_auth, "owned_domains": new_domains, "updated_at": self._now_iso()}},
        )
        for p in self.get_workspace_people(workspace_id):
            if p["id"] == person_id:
                return p
        return None

    def merge_or_rename_person(self, workspace_id: str, old_name: str, new_name: str) -> None:
        old_clean, _ = self.parse_speaker_identity(old_name)
        new_clean, new_role = self.parse_speaker_identity(new_name)
        if not new_clean or self._is_placeholder_person(new_clean):
            return
        old_row = self._clean(
            self.db["workspace_people"].find_one({
                "workspace_id": workspace_id,
                "name": {"$regex": f"^{re.escape(old_clean)}$", "$options": "i"},
            })
        )
        new_row = self._clean(
            self.db["workspace_people"].find_one({
                "workspace_id": workspace_id,
                "name": {"$regex": f"^{re.escape(new_clean)}$", "$options": "i"},
            })
        )
        if old_row and new_row and old_row["id"] != new_row["id"]:
            merged = list(new_row.get("owned_domains") or [])
            seen = {d.lower() for d in merged}
            for d in old_row.get("owned_domains") or []:
                if d.lower() not in seen:
                    merged.append(d)
                    seen.add(d.lower())
            self.db["workspace_people"].update_one(
                {"id": new_row["id"]},
                {"$set": {"owned_domains": merged, "updated_at": self._now_iso()}},
            )
            self.db["workspace_people"].delete_one({"id": old_row["id"]})
        elif old_row and not new_row:
            self.db["workspace_people"].update_one(
                {"id": old_row["id"]},
                {"$set": {"name": new_clean, "updated_at": self._now_iso()}},
            )
        else:
            self.upsert_person_profile(workspace_id, new_clean, role=new_role)

    def find_domain_owner(self, workspace_id: str, topic_or_text: str) -> Optional[Dict[str, Any]]:
        low = (topic_or_text or "").lower()
        if not low:
            return None
        people = self.get_workspace_people(workspace_id)
        best = None
        best_score = 0
        for p in people:
            score = 0
            for dom in p.get("owned_domains", []):
                dom_low = dom.lower()
                if dom_low in low or any(tok in low for tok in dom_low.split() if len(tok) > 2):
                    score += 3
            if p.get("authority_level") == "lead":
                score += 2
            elif p.get("authority_level") == "owner":
                score += 1
            if score > best_score and score >= 3:
                best_score = score
                best = p
        return best
