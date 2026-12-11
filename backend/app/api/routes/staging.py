import re
import uuid
from fastapi import APIRouter, HTTPException, Header
from typing import List, Dict, Any, Optional
from app.config import settings
from app.database import db
from app.plans import get_plan_limits, has_plan_permission
from app.security import extract_bearer_user_id
from app.schemas.payloads import (
    ConflictResolveRequest,
    ActionItemUpdateRequest,
    StagingCommitRequest,
    CommitResponse,
    OpenDecisionResolveRequest,
    ExtractedDecision,
    ExtractedActionItem,
    OpenDecision,
    ConflictRecord,
    DiarizedTurn,
    DecisionStatus,
)
from app.services.tracker_service import tracker_service
from app.services.memory_service import memory_service
from app.services.audit_service import audit_service, parse_deadline_comparable
from app.services.extractor_service import extractor_service

router = APIRouter(prefix="/api/staging", tags=["Staging & Governance"])


def _authorize_staging_ws(ws_id: str, authorization: Optional[str]) -> None:
    plan_info = db.get_workspace_plan_and_usage(ws_id)
    if ws_id != "ws_default" or plan_info["plan_tier"] != "free":
        user_id = extract_bearer_user_id(authorization)
        if not user_id:
            raise HTTPException(status_code=401, detail="Authentication required for this workspace.")
        if not db.user_has_workspace_access(user_id, ws_id):
            raise HTTPException(status_code=403, detail="Access denied to requested workspace.")


def _refresh_meeting_brief(meeting_id: str, ws_id: str) -> None:
    meeting = db.get_meeting(meeting_id, workspace_id=ws_id)
    if not meeting:
        return
    turns = [DiarizedTurn(**t) for t in meeting.get("turns", [])]
    decisions = [ExtractedDecision(**d) for d in db.get_decisions_by_meeting(meeting_id)]
    open_decisions = [OpenDecision(**o) for o in db.get_open_decisions_by_meeting(meeting_id)]
    actions = [ExtractedActionItem(**a) for a in db.get_action_items_by_meeting(meeting_id)]
    conflicts = [ConflictRecord(**c) for c in db.get_conflicts_by_meeting(meeting_id)]
    brief = extractor_service.build_meeting_brief(
        title=meeting["title"],
        date=meeting["date"],
        turns=turns,
        decisions=decisions,
        open_decisions=open_decisions,
        action_items=actions,
        action_updates=[],
        conflicts=conflicts,
    )
    db.save_meeting_brief(meeting_id, brief.model_dump(), workspace_id=ws_id)


@router.post("/conflicts/{conflict_id}/resolve")
async def resolve_conflict(
    conflict_id: str,
    payload: ConflictResolveRequest,
    authorization: Optional[str] = Header(None),
):
    """
    Human-in-the-Loop Conflict Resolution:
    - OVERRIDE_PAST: Supersedes historical decision (or authorizes action override/handoff).
    - EDIT_NEW: Modifies candidate decision or action item, re-embeds, and re-audits against institutional memory.
    - DISMISS: Drops candidate decision or blocks/unapproves conflicting action item.
    """
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM conflicts WHERE id = ?", (conflict_id,))
        row = cursor.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Conflict record not found")
        conflict = dict(row)

        cand_id = conflict["candidate_decision_id"]
        hist_id = conflict["historical_decision_id"]

        cursor.execute("SELECT * FROM decisions WHERE id = ?", (cand_id,))
        cand_dec_row = cursor.fetchone()
        cursor.execute("SELECT * FROM decisions WHERE id = ?", (hist_id,))
        hist_dec_row = cursor.fetchone()
        cursor.execute("SELECT * FROM action_items WHERE id = ?", (cand_id,))
        cand_act_row = cursor.fetchone()
        cursor.execute("SELECT * FROM action_items WHERE id = ?", (hist_id,))
        hist_act_row = cursor.fetchone()

    ws_id = conflict.get("workspace_id") or "ws_default"
    _authorize_staging_ws(ws_id, authorization)

    plan_info = db.get_workspace_plan_and_usage(ws_id)
    limits = get_plan_limits(plan_info["plan_tier"])
    allow_llm = limits.allow_gemini_llm and has_plan_permission(limits, "model:gemini_llm") and bool(settings.GEMINI_API_KEY)
    effective_key = settings.GEMINI_API_KEY if allow_llm else None

    choice = payload.resolution_choice
    new_conflicts: List[ConflictRecord] = []
    updated_cand_stmt: Optional[str] = None

    if cand_dec_row or not cand_act_row:
        # Decision-level conflict
        cand_dec = dict(cand_dec_row) if cand_dec_row else None
        if choice == "OVERRIDE_PAST":
            if hist_dec_row:
                db.update_decision_status(hist_id, status="SUPERSEDED", superseded_by_id=cand_id)
            db.update_decision_status(cand_id, status="ACTIVE")
        elif choice == "EDIT_NEW":
            if payload.edited_statement and cand_dec:
                edited = payload.edited_statement.strip()
                updated_cand_stmt = edited
                embed_text = f"Topic: {cand_dec['topic']}. Statement: {edited}"
                new_vec = await memory_service.get_embedding(
                    embed_text,
                    allow_llm=allow_llm,
                    api_key_override=effective_key,
                )
                db.update_decision_status(
                    cand_id,
                    status="ACTIVE",
                    statement=edited,
                    embedding=new_vec,
                )
                # Re-audit edited stance against institutional memory
                cand_for_audit = {**cand_dec, "statement": edited, "embedding": new_vec}
                similar_past = await memory_service.search_similar_decisions(
                    topic=cand_dec["topic"],
                    statement=edited,
                    exclude_meeting_id=conflict.get("meeting_id"),
                    top_k=3,
                    threshold=0.50,
                    workspace_id=ws_id,
                    precomputed_embedding=new_vec,
                    allow_llm=allow_llm,
                    api_key_override=effective_key,
                )
                if similar_past:
                    new_conflicts = await audit_service.audit_decision_conflicts(
                        candidate_decision=cand_for_audit,
                        historical_matches=similar_past,
                        meeting_id=conflict.get("meeting_id") or cand_dec["meeting_id"],
                        allow_llm=allow_llm,
                        api_key_override=effective_key,
                    )
                    if new_conflicts:
                        db.save_conflicts([c.model_dump() for c in new_conflicts], workspace_id=ws_id)
        elif choice == "DISMISS":
            db.update_decision_status(cand_id, status="DROPPED")
    else:
        # Action-level conflict (DEPENDENCY_DEADLOCK / OWNER_DISPUTE)
        cand_act = dict(cand_act_row)
        meeting_id = conflict.get("meeting_id") or cand_act.get("meeting_id") or ""
        meeting = db.get_meeting(meeting_id, workspace_id=ws_id) if meeting_id else None
        m_title = meeting["title"] if meeting else "Staging Governance"
        m_date = meeting["date"] if meeting else ""

        if choice == "OVERRIDE_PAST":
            db.update_action_item(cand_id, {"is_approved": True, "status": "RUNNING"})
            if conflict.get("conflict_type") == "OWNER_DISPUTE" and hist_act_row:
                hist_act = dict(hist_act_row)
                db.record_action_history_event(
                    action_id=cand_id,
                    workspace_id=ws_id,
                    meeting_id=meeting_id,
                    meeting_title=m_title,
                    meeting_date=m_date,
                    event_type="HANDED_OFF",
                    assignee=cand_act["assignee"],
                    previous_assignee=hist_act["assignee"],
                    change_summary=f"Governance override authorized ownership shift from {hist_act['assignee']} to {cand_act['assignee']}.",
                    verbatim_quote=cand_act.get("verbatim_quote"),
                    speaker=cand_act["assignee"],
                )
            elif conflict.get("conflict_type") == "DEPENDENCY_DEADLOCK":
                db.record_action_history_event(
                    action_id=cand_id,
                    workspace_id=ws_id,
                    meeting_id=meeting_id,
                    meeting_title=m_title,
                    meeting_date=m_date,
                    event_type="MODIFIED",
                    assignee=cand_act["assignee"],
                    change_summary="Dependency schedule override acknowledged by reviewer.",
                    verbatim_quote=cand_act.get("verbatim_quote"),
                    speaker=cand_act["assignee"],
                )
        elif choice == "EDIT_NEW":
            updates: Dict[str, Any] = {"is_approved": True, "status": "RUNNING"}
            if payload.edited_deadline:
                updates["deadline"] = payload.edited_deadline.strip()
            if payload.edited_assignee:
                updates["assignee"] = payload.edited_assignee.strip()
            if payload.edited_statement:
                edited_text = payload.edited_statement.strip()
                # If caller edited deadline inline (e.g. "Next Friday" or "Run tests on Saturday"), detect it
                if not payload.edited_deadline and parse_deadline_comparable(edited_text, m_date):
                    m_dl = re.search(
                        r'\b((?:next\s+)?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|today|tomorrow|\d{4}-\d{2}-\d{2}|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+\d{1,2}(?:st|nd|rd|th)?))\b',
                        edited_text,
                        re.IGNORECASE,
                    )
                    if m_dl and len(edited_text.split()) <= 4:
                        updates["deadline"] = m_dl.group(1).strip()
                    else:
                        updates["task"] = edited_text
                        if m_dl:
                            updates["deadline"] = m_dl.group(1).strip()
                else:
                    updates["task"] = edited_text
            db.update_action_item(cand_id, updates)
            updated_cand = {**cand_act, **updates}
            updated_cand_stmt = f"{updated_cand['task']} (Assigned to {updated_cand['assignee']}, Due: {updated_cand.get('deadline')})"

            past_tasks = [a for a in db.get_all_active_tasks(workspace_id=ws_id) if a.get("id") != cand_id]
            new_conflicts = audit_service.audit_action_conflicts(
                candidate_actions=[updated_cand],
                historical_actions=past_tasks,
                meeting_id=meeting_id,
                meeting_date=m_date,
                people_profiles=db.get_workspace_people(ws_id),
            )
            if new_conflicts:
                db.save_conflicts([c.model_dump() for c in new_conflicts], workspace_id=ws_id)
        elif choice == "DISMISS":
            db.update_action_item(cand_id, {"is_approved": False, "status": "BLOCKED"})

    db.resolve_conflict(
        conflict_id,
        choice,
        candidate_statement=updated_cand_stmt,
    )
    if conflict.get("meeting_id"):
        _refresh_meeting_brief(conflict["meeting_id"], ws_id)

    return {
        "status": "success",
        "conflict_id": conflict_id,
        "resolution_choice": choice,
        "new_conflicts_count": len(new_conflicts),
        "message": (
            f"Conflict resolved using action '{choice}', but edited stance raised {len(new_conflicts)} new collision(s)."
            if new_conflicts
            else f"Conflict resolved using action '{choice}'."
        ),
    }


@router.post("/open-decisions/{open_decision_id}/resolve")
async def resolve_open_decision(
    open_decision_id: str,
    payload: OpenDecisionResolveRequest,
    authorization: Optional[str] = Header(None),
):
    """
    Converts an open meeting question ('decision to be made') into a ratified institutional
    decision (with immediate collision audit) or defers it.
    """
    open_dec = db.get_open_decision(open_decision_id)
    if not open_dec:
        raise HTTPException(status_code=404, detail="Open decision not found.")

    ws_id = open_dec.get("workspace_id") or "ws_default"
    _authorize_staging_ws(ws_id, authorization)

    meeting_id = open_dec["meeting_id"]
    if payload.action == "DEFER":
        db.resolve_open_decision(open_decision_id, status="DEFERRED")
        _refresh_meeting_brief(meeting_id, ws_id)
        return {"status": "success", "open_decision_id": open_decision_id, "resolution": "DEFERRED", "conflicts": []}

    statement = (payload.decision_statement or "").strip()
    if not statement:
        raise HTTPException(status_code=400, detail="A decision_statement is required to ratify an open decision.")

    decider = (payload.decider or open_dec.get("suggested_owner") or open_dec.get("raised_by") or "Team Lead").strip()
    topic = (payload.topic or open_dec.get("topic") or "Operations & Strategy").strip()

    plan_info = db.get_workspace_plan_and_usage(ws_id)
    limits = get_plan_limits(plan_info["plan_tier"])
    allow_llm = limits.allow_gemini_llm and has_plan_permission(limits, "model:gemini_llm") and bool(settings.GEMINI_API_KEY)
    effective_key = settings.GEMINI_API_KEY if allow_llm else None

    dec_id = f"dec_{uuid.uuid4().hex[:8]}"
    new_dec = ExtractedDecision(
        id=dec_id,
        meeting_id=meeting_id,
        topic=topic,
        statement=statement,
        speaker=decider,
        turn_index=int(open_dec.get("turn_index", 0)),
        verbatim_quote=open_dec.get("verbatim_quote") or statement,
        status=DecisionStatus.ACTIVE,
    )
    dec_dict = new_dec.model_dump()
    dec_vec = await memory_service.get_embedding(
        f"Topic: {topic}. Statement: {statement}",
        allow_llm=allow_llm,
        api_key_override=effective_key,
    )
    dec_dict["embedding"] = dec_vec

    past_decisions = db.get_all_active_decisions(exclude_meeting_id=meeting_id, workspace_id=ws_id)
    similar_past = await memory_service.search_similar_decisions(
        topic=topic,
        statement=statement,
        exclude_meeting_id=meeting_id,
        top_k=3,
        threshold=0.50,
        workspace_id=ws_id,
        precomputed_embedding=dec_vec,
        past_decisions_cache=past_decisions,
        allow_llm=allow_llm,
        api_key_override=effective_key,
    )
    conflicts: List[ConflictRecord] = []
    if similar_past:
        conflicts = await audit_service.audit_decision_conflicts(
            candidate_decision=dec_dict,
            historical_matches=similar_past,
            meeting_id=meeting_id,
            allow_llm=allow_llm,
            api_key_override=effective_key,
        )

    db.save_decisions([dec_dict], workspace_id=ws_id)
    if conflicts:
        db.save_conflicts([c.model_dump() for c in conflicts], workspace_id=ws_id)
    db.resolve_open_decision(open_decision_id, status="RESOLVED", resolved_decision_id=dec_id)
    db.upsert_person_profile(ws_id, decider, domains=[topic], meeting_id=meeting_id)
    _refresh_meeting_brief(meeting_id, ws_id)

    return {
        "status": "success",
        "open_decision_id": open_decision_id,
        "resolution": "RESOLVED",
        "decision": new_dec,
        "conflicts": conflicts,
    }

@router.patch("/actions/{action_id}")
async def update_action_item(
    action_id: str,
    updates: ActionItemUpdateRequest,
    authorization: Optional[str] = Header(None),
):
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT workspace_id FROM action_items WHERE id = ?", (action_id,))
        row = cursor.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Action item not found")
        _authorize_staging_ws(row["workspace_id"] or "ws_default", authorization)

    update_data = {k: v for k, v in updates.model_dump().items() if v is not None}
    if not update_data:
        raise HTTPException(status_code=400, detail="No fields provided for update")
    
    db.update_action_item(action_id, update_data)
    return {"status": "success", "action_id": action_id, "updated": update_data}

@router.post("/meetings/{meeting_id}/commit", response_model=CommitResponse)
async def commit_meeting_staging(
    meeting_id: str,
    payload: StagingCommitRequest,
    x_workspace_id: Optional[str] = Header("ws_default"),
    authorization: Optional[str] = Header(None),
):
    """
    Governance Gate:
    Dispatches approved tasks to Linear / GitHub and commits decisions to long-term memory.
    Blocks dispatch if any unresolved conflicts remain!
    """
    ws_id = x_workspace_id.strip() if isinstance(x_workspace_id, str) and x_workspace_id.strip() else "ws_default"
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT workspace_id FROM meetings WHERE id = ?", (meeting_id,))
        m_row = cursor.fetchone()
        if m_row and m_row["workspace_id"]:
            ws_id = m_row["workspace_id"]

    _authorize_staging_ws(ws_id, authorization)

    plan_info = db.get_workspace_plan_and_usage(ws_id)
    limits = get_plan_limits(plan_info["plan_tier"])

    conflicts = db.get_conflicts_by_meeting(meeting_id)
    unresolved = [c for c in conflicts if not c["resolved"]]

    if unresolved:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot commit: {len(unresolved)} conflict(s) remain unresolved. Please resolve conflicts before posting to tracker."
        )

    # 1. Dispatch approved action items to Tracker (live gated to Pro/Max role)
    can_live = limits.allow_live_dispatch and has_plan_permission(limits, "tracker:live")
    created_tickets = await tracker_service.dispatch_action_items(
        action_ids=payload.approved_action_ids,
        provider=payload.tracker_target,
        workspace_id=ws_id,
        allow_live=can_live,
    )

    # 2. Update meeting status to COMMITTED
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("UPDATE meetings SET status = 'COMMITTED' WHERE id = ?", (meeting_id,))
        conn.commit()

    # 3. Retrieve stats
    all_decisions = db.get_decisions_by_meeting(meeting_id)
    active_count = sum(1 for d in all_decisions if d["status"] == "ACTIVE")
    superseded_count = sum(1 for d in all_decisions if d["status"] == "SUPERSEDED")

    mode_note = "" if limits.allow_live_dispatch else " (Mock preview on Free plan — upgrade to Pro for live issue sync)"
    return CommitResponse(
        success=True,
        meeting_id=meeting_id,
        created_tickets=created_tickets,
        active_decisions_count=active_count,
        superseded_decisions_count=superseded_count,
        message=f"Successfully dispatched {len(created_tickets)} tasks to {payload.tracker_target.upper()} and synchronized institutional memory.{mode_note}"
    )

