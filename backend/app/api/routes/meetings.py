import asyncio
import re
import struct
import uuid
import json
from datetime import datetime
from fastapi import APIRouter, HTTPException, UploadFile, File, Form, Header, status
from typing import List, Dict, Any, Optional, Callable, Set, Tuple
from app.config import settings
from app.database import db
from app.plans import PlanLimits, get_plan_limits, has_plan_permission
from app.security import extract_bearer_user_id
from app.schemas.payloads import (
    TranscriptIngestRequest,
    MeetingIngestResponse,
    DiarizedTurn,
    ExtractedDecision,
    ExtractedActionItem,
    ActionLifecycleUpdate,
    ConflictRecord,
    DecisionStatus,
    OpenDecision,
    MeetingBrief,
    SpeakerRenameRequest,
    ClientVoiceMatchRequest,
    BiometricPolicyUpdateRequest,
    IngestJobStatusResponse,
)
from app.services.extractor_service import extractor_service
from app.services.memory_service import memory_service
from app.services.audit_service import audit_service
from app.services.voiceprint_service import voiceprint_service

router = APIRouter(prefix="/api/meetings", tags=["Meetings"])

# Keep strong references to running async ingest tasks so Python GC never cancels them prematurely
_BACKGROUND_TASKS: Set[asyncio.Task] = set()

MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB upload limit to prevent OOM on web dynos

def _resolve_ws_id(val: Any) -> str:
    return val if isinstance(val, str) and val.strip() else "ws_default"

def _authorize_workspace(ws_id: str, authorization: Optional[str]) -> Optional[str]:
    """Enforce signed token & workspace membership; paid roles always require verified auth."""
    if ws_id == "ws_default":
        plan_info = db.get_workspace_plan_and_usage(ws_id)
        if plan_info["plan_tier"] == "free":
            return extract_bearer_user_id(authorization)
    user_id = extract_bearer_user_id(authorization)
    if not user_id:
        raise HTTPException(status_code=401, detail="Authentication required for this workspace.")
    if not db.user_has_workspace_access(user_id, ws_id):
        raise HTTPException(status_code=403, detail="Access denied to requested workspace.")
    return user_id


def _resolve_workspace_execution_policy(ws_id: str) -> Tuple[PlanLimits, Dict[str, Any], Optional[str]]:
    """Resolve signed entitlement role, limits, usage, and effective Gemini API key."""
    plan_info = db.get_workspace_plan_and_usage(ws_id)
    limits = get_plan_limits(plan_info["plan_tier"])
    can_llm = limits.allow_gemini_llm and has_plan_permission(limits, "model:gemini_llm")
    effective_key = settings.GEMINI_API_KEY if can_llm else None
    return limits, plan_info, effective_key


def _estimate_audio_seconds(
    filename: str,
    content_bytes: bytes,
    reported_duration_sec: Optional[float] = None,
) -> float:
    """Deterministically bound audio duration using RIFF WAV headers or byte-rate fallback."""
    wav_sec = 0.0
    if filename.endswith(".wav") and len(content_bytes) >= 44 and content_bytes[:4] == b"RIFF":
        try:
            byte_rate = struct.unpack("<I", content_bytes[28:32])[0]
            if byte_rate > 0:
                wav_sec = max(0.0, (len(content_bytes) - 44) / float(byte_rate))
        except Exception:
            wav_sec = 0.0
    fallback_sec = max(5.0, len(content_bytes) / 16000.0) if len(content_bytes) > 0 else 0.0
    server_est = wav_sec if wav_sec > 0 else fallback_sec
    rep = float(reported_duration_sec) if (reported_duration_sec is not None and reported_duration_sec > 0) else 0.0
    return round(max(server_est, rep), 2)


def _check_audio_quotas(limits: PlanLimits, plan_info: Dict[str, Any], est_sec: float) -> None:
    if est_sec > limits.max_single_audio_seconds:
        max_min = max(1, limits.max_single_audio_seconds // 60)
        raise HTTPException(
            status_code=402,
            detail=(
                f"{limits.display_name} plan supports audio clips up to {max_min} min "
                f"({est_sec / 60.0:.1f} min detected). Upgrade to Pro or Max to upload longer recordings."
            ),
        )
    used_sec = float(plan_info.get("audio_seconds_used") or 0.0)
    projected_min = (used_sec + est_sec) / 60.0
    if projected_min > limits.max_audio_minutes_per_month:
        used_min = float(plan_info.get("audio_minutes_used_this_month") or 0.0)
        raise HTTPException(
            status_code=402,
            detail=(
                f"Monthly audio quota reached ({used_min:.1f}/{limits.max_audio_minutes_per_month} min "
                f"on {limits.display_name} plan). Upgrade your workspace plan to continue."
            ),
        )

def _find_matching_task(task_text: str, speaker_hint: str, candidate_tasks: List[Dict[str, Any]], current_meeting_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    import re
    stop_words = {"with", "from", "that", "this", "have", "will", "been", "done", "test", "testing", "complete", "officially", "deploy", "deployed", "endpoint", "and", "the", "for", "our", "all"}
    words = [w.lower() for w in re.findall(r'[a-zA-Z]{3,}', task_text) if w.lower() not in stop_words]
    best_match = None
    best_score = 0
    speaker_clean = speaker_hint.split("(")[0].strip().lower()

    for pt in candidate_tasks:
        if current_meeting_id and pt.get("meeting_id") == current_meeting_id:
            continue
        pt_task = pt.get("task", "").lower()
        pt_assignee = pt.get("assignee", "").lower()
        
        assignee_matches = bool(speaker_clean and (speaker_clean in pt_assignee or pt_assignee in speaker_clean))
        word_matches = sum(1 for w in words if w in pt_task)
        
        if word_matches == 0:
            continue

        score = word_matches * 5
        if assignee_matches:
            score += 20
        else:
            score -= 10

        if score > best_score and score >= 10:
            best_score = score
            best_match = pt

    return best_match

async def _process_turns_and_audit(
    meeting_id: str,
    title: str,
    date: str,
    turns: List[DiarizedTurn],
    workspace_id: str = "ws_default"
) -> MeetingIngestResponse:
    workspace_id = _resolve_ws_id(workspace_id)
    limits, _, effective_key = _resolve_workspace_execution_policy(workspace_id)
    allow_llm = limits.allow_gemini_llm and bool(effective_key)

    # 1. Save meeting record
    db.save_meeting(
        meeting_id=meeting_id,
        title=title,
        date=date,
        turns=[t.model_dump() for t in turns],
        workspace_id=workspace_id
    )

    # 2. Extract decisions, new action items, and lifecycle updates
    decisions, action_items, action_updates = await extractor_service.extract_items(
        turns,
        meeting_id,
        allow_llm=allow_llm,
        api_key_override=effective_key,
    )

    # 2b. Sync People, Roles & Domain Ownership from speakers, decisions, and action items
    for t in turns:
        db.upsert_person_profile(workspace_id, t.speaker, meeting_id=meeting_id)
    for d in decisions:
        domains = [d.topic] if d.topic else []
        domains.extend(audit_service.infer_domains_for_text(d.statement))
        db.upsert_person_profile(workspace_id, d.speaker, domains=domains, meeting_id=meeting_id)
    for a in action_items:
        domains = audit_service.infer_domains_for_text(a.task)
        db.upsert_person_profile(workspace_id, a.assignee, domains=domains, meeting_id=meeting_id)

    people_profiles = db.get_workspace_people(workspace_id)

    # 3. Vector embedding & Cross-meeting decision audit (parallelized cleanly)
    all_conflicts: List[ConflictRecord] = []
    decisions_to_store: List[Dict[str, Any]] = []

    if decisions:
        past_decisions_cache = db.get_all_active_decisions(exclude_meeting_id=meeting_id, workspace_id=workspace_id)

        async def _audit_one_decision(dec: ExtractedDecision):
            dec_dict = dec.model_dump()
            embed_text = f"Topic: {dec.topic}. Statement: {dec.statement}"
            dec_vec = await memory_service.get_embedding(
                embed_text,
                allow_llm=allow_llm,
                api_key_override=effective_key,
            )
            dec_dict["embedding"] = dec_vec

            domain_owner = db.find_domain_owner(workspace_id, f"{dec.topic} {dec.statement}")
            speaker_clean = db.parse_speaker_identity(dec.speaker)[0].lower()
            owner_note = None
            if domain_owner and domain_owner["name"].lower() != speaker_clean:
                owner_note = f"Domain owner: {domain_owner['name']} ({domain_owner['role']}) owns {dec.topic}"

            similar_past = await memory_service.search_similar_decisions(
                topic=dec.topic,
                statement=dec.statement,
                exclude_meeting_id=meeting_id,
                top_k=3,
                threshold=0.50,
                workspace_id=workspace_id,
                precomputed_embedding=dec_vec,
                past_decisions_cache=past_decisions_cache,
                allow_llm=allow_llm,
                api_key_override=effective_key,
            )
            found_conflicts: List[ConflictRecord] = []
            if similar_past:
                found_conflicts = await audit_service.audit_decision_conflicts(
                    candidate_decision=dec_dict,
                    historical_matches=similar_past,
                    meeting_id=meeting_id,
                    allow_llm=allow_llm,
                    api_key_override=effective_key,
                    owner_note=owner_note,
                )
            return dec_dict, found_conflicts

        audit_results = await asyncio.gather(*(_audit_one_decision(d) for d in decisions))
        for dec_dict, found_conflicts in audit_results:
            decisions_to_store.append(dec_dict)
            all_conflicts.extend(found_conflicts)

        # 3b. Intra-meeting contradictions (if two decisions inside the same meeting clash)
        intra_conflicts = await audit_service.audit_intra_meeting_decisions(
            decisions_to_store,
            meeting_id=meeting_id,
            allow_llm=allow_llm,
            api_key_override=effective_key,
            existing_conflicts=all_conflicts,
        )
        all_conflicts.extend(intra_conflicts)

    # 4. Action Item Cross-Meeting Architectural Collisions (Dependency Deadlocks & Owner Disputes)
    past_tasks = db.get_all_active_tasks(workspace_id=workspace_id)
    candidate_action_dicts = [a.model_dump() for a in action_items]
    action_conflicts = audit_service.audit_action_conflicts(
        candidate_actions=candidate_action_dicts,
        historical_actions=past_tasks,
        meeting_id=meeting_id,
        meeting_date=date,
        people_profiles=people_profiles,
    )
    all_conflicts.extend(action_conflicts)

    # 4b. Decision vs. Active Action Item Collisions
    if decisions_to_store and past_tasks:
        dec_act_conflicts = audit_service.audit_decision_vs_actions(
            candidate_decisions=decisions_to_store,
            historical_actions=past_tasks,
            meeting_id=meeting_id,
            existing_conflicts=all_conflicts,
        )
        all_conflicts.extend(dec_act_conflicts)

    # 5. Process and Correlate Action Lifecycle Updates (Completions, Handoffs, Modifications)
    # Deduplicate: An utterance that created a NEW action item in this meeting must NOT produce a duplicate action_update
    new_action_turns = {a.turn_index for a in action_items}
    new_action_task_names = [a.task.lower() for a in action_items]

    filtered_updates: List[ActionLifecycleUpdate] = []
    for update in action_updates:
        # 1. Skip if from the same turn as a new action item
        if update.turn_index in new_action_turns:
            continue
        # 2. Skip HANDED_OFF if previous assignee is missing or identical to new assignee (initial commitment, not a transfer)
        if update.update_type == "HANDED_OFF":
            prev = (update.previous_assignee or "").strip().lower()
            curr = (update.assignee or "").strip().lower()
            if not prev or prev in ["none", "null", "unknown", curr]:
                continue
        # 3. Skip if task title directly duplicates an action item created in this meeting
        upd_task_clean = update.task.lower()
        if any(upd_task_clean in t or t in upd_task_clean for t in new_action_task_names):
            continue
        filtered_updates.append(update)
    action_updates = filtered_updates

    for update in action_updates:
        query_text = f"{update.task} {update.verbatim_quote}"
        matched = _find_matching_task(query_text, update.speaker, past_tasks, current_meeting_id=meeting_id)
        
        if matched:
            update.action_id = matched["id"]
            if update.update_type == "COMPLETED":
                db.update_action_status(
                    action_id=matched["id"],
                    status="CLOSED",
                    meeting_id=meeting_id,
                    note=update.details,
                    workspace_id=workspace_id
                )
                db.record_action_history_event(
                    action_id=matched["id"],
                    workspace_id=workspace_id,
                    meeting_id=meeting_id,
                    meeting_title=title,
                    meeting_date=date,
                    event_type="COMPLETED",
                    assignee=matched.get("assignee", update.assignee),
                    change_summary=update.details,
                    verbatim_quote=update.verbatim_quote,
                    speaker=update.speaker
                )
            elif update.update_type == "HANDED_OFF":
                prev_assignee = update.previous_assignee or matched.get("assignee")
                with db.get_connection() as conn:
                    cursor = conn.cursor()
                    cursor.execute("UPDATE action_items SET assignee = ? WHERE id = ?", (update.assignee, matched["id"]))
                    conn.commit()
                db.record_action_history_event(
                    action_id=matched["id"],
                    workspace_id=workspace_id,
                    meeting_id=meeting_id,
                    meeting_title=title,
                    meeting_date=date,
                    event_type="HANDED_OFF",
                    assignee=update.assignee,
                    previous_assignee=prev_assignee,
                    change_summary=update.details,
                    verbatim_quote=update.verbatim_quote,
                    speaker=update.speaker
                )
            elif update.update_type == "MODIFIED":
                db.record_action_history_event(
                    action_id=matched["id"],
                    workspace_id=workspace_id,
                    meeting_id=meeting_id,
                    meeting_title=title,
                    meeting_date=date,
                    event_type="MODIFIED",
                    assignee=matched.get("assignee", update.assignee),
                    change_summary=update.details,
                    verbatim_quote=update.verbatim_quote,
                    speaker=update.speaker
                )
        else:
            # Only create fallback standalone record if it was explicitly COMPLETED in this meeting
            if update.update_type == "COMPLETED":
                new_act_id = f"act_{uuid.uuid4().hex[:8]}"
                new_act = {
                    "id": new_act_id,
                    "workspace_id": workspace_id,
                    "meeting_id": meeting_id,
                    "task": update.task,
                    "assignee": update.assignee,
                    "deadline": "Completed in Meeting",
                    "priority": "medium",
                    "turn_index": update.turn_index,
                    "verbatim_quote": update.verbatim_quote,
                    "is_approved": 1,
                    "status": "CLOSED",
                    "closed_in_meeting_id": meeting_id
                }
                db.save_action_items([new_act], workspace_id=workspace_id)
                db.record_action_history_event(
                    action_id=new_act_id,
                    workspace_id=workspace_id,
                    meeting_id=meeting_id,
                    meeting_title=title,
                    meeting_date=date,
                    event_type="COMPLETED",
                    assignee=update.assignee,
                    previous_assignee=update.previous_assignee,
                    change_summary=update.details,
                    verbatim_quote=update.verbatim_quote,
                    speaker=update.speaker
                )
                update.action_id = new_act_id

    # 6. Extract Open Decisions ("Decisions to Be Made") & Build Meeting Brief
    open_decisions = await extractor_service.extract_open_decisions(
        turns=turns,
        meeting_id=meeting_id,
        existing_decisions=decisions,
        existing_actions=action_items,
        people_profiles=people_profiles,
        allow_llm=allow_llm,
        api_key_override=effective_key,
    )
    meeting_brief = extractor_service.build_meeting_brief(
        title=title,
        date=date,
        turns=turns,
        decisions=decisions,
        open_decisions=open_decisions,
        action_items=action_items,
        action_updates=action_updates,
        conflicts=all_conflicts,
    )

    # 7. Save Decisions, Open Decisions, Actions, Conflicts & Brief to Database
    db.save_decisions(decisions_to_store, workspace_id=workspace_id)
    db.save_open_decisions([o.model_dump() for o in open_decisions], workspace_id=workspace_id)
    db.save_action_items(candidate_action_dicts, workspace_id=workspace_id)
    if all_conflicts:
        db.save_conflicts([c.model_dump() for c in all_conflicts], workspace_id=workspace_id)
    db.save_meeting_brief(meeting_id, meeting_brief.model_dump(), workspace_id=workspace_id)

    unresolved_count = sum(1 for c in all_conflicts if not c.resolved)

    return MeetingIngestResponse(
        meeting_id=meeting_id,
        meeting_title=title,
        date=date,
        status="STAGED",
        turns=turns,
        decisions=decisions,
        open_decisions=open_decisions,
        action_items=action_items,
        action_updates=action_updates,
        conflicts=all_conflicts,
        has_conflicts=len(all_conflicts) > 0,
        unresolved_conflict_count=unresolved_count,
        meeting_brief=meeting_brief,
    )

@router.post("/ingest", response_model=MeetingIngestResponse)
async def ingest_meeting(
    payload: TranscriptIngestRequest,
    x_workspace_id: Optional[str] = Header("ws_default"),
    authorization: Optional[str] = Header(None),
):
    meeting_id = f"meet_{uuid.uuid4().hex[:8]}"
    ws_id = _resolve_ws_id(x_workspace_id)
    _authorize_workspace(ws_id, authorization)

    if payload.turns and len(payload.turns) > 0:
        turns = payload.turns
    elif payload.raw_text:
        turns = extractor_service.parse_raw_text(payload.raw_text)
    else:
        raise HTTPException(status_code=400, detail="Either 'turns' or 'raw_text' must be provided.")

    clusters_to_save: Dict[str, Dict[str, Any]] = {}
    if payload.speaker_clusters:
        raw_clusters = {
            k: v.model_dump() for k, v in payload.speaker_clusters.items()
        }
        biometrics_enabled = db.get_workspace_biometric_policy(ws_id)
        known_profiles = db.get_speaker_profiles(ws_id) if biometrics_enabled else []
        if known_profiles:
            _, matched_clusters, remap = voiceprint_service.match_client_clusters([], raw_clusters, known_profiles)
            if remap:
                for t in turns:
                    if t.speaker in remap:
                        t.speaker = remap[t.speaker]
            clusters_to_save = matched_clusters
        else:
            clusters_to_save = raw_clusters

    res = await _process_turns_and_audit(meeting_id, payload.meeting_title, payload.date, turns, workspace_id=ws_id)
    if clusters_to_save:
        db.save_meeting_speaker_clusters(meeting_id, ws_id, clusters_to_save)
    db.record_workspace_usage(ws_id, audio_seconds=0.0, meetings_delta=1)
    return res

def _parse_ts_seconds(ts: str) -> Optional[float]:
    if not ts:
        return None
    parts = [p.strip() for p in ts.split(":") if p.strip().isdigit()]
    if len(parts) == 2:
        return int(parts[0]) * 60.0 + int(parts[1])
    if len(parts) == 3:
        return int(parts[0]) * 3600.0 + int(parts[1]) * 60.0 + int(parts[2])
    return None


def _is_generic_speaker_label(label: str) -> bool:
    s = (label or "").strip().lower()
    if not s:
        return True
    if s in {"speaker", "unknown", "user", "participant", "unidentified", "guest"}:
        return True
    return bool(re.match(r"^(?:speaker|participant|voice|person|man|woman)[\s_-]*(?:\d+|[a-z])$", s))


def _align_turns_with_acoustic_segments(
    turns: List[DiarizedTurn],
    acoustic_segments: List[Dict[str, Any]],
) -> List[DiarizedTurn]:
    if not turns or not acoustic_segments:
        return turns

    distinct_turn_speakers = {
        (t.speaker or "").strip() for t in turns if (t.speaker or "").strip()
    }
    has_native_multi_speaker_turns = len(distinct_turn_speakers) >= 2

    aligned: List[DiarizedTurn] = []
    votes_by_turn_spk: Dict[str, Dict[str, int]] = {}
    segment_hits: List[Optional[Dict[str, Any]]] = []

    for idx, t in enumerate(turns):
        t_sec = _parse_ts_seconds(t.timestamp)
        matched_seg: Optional[Dict[str, Any]] = None

        if t_sec is not None:
            best_dist = float("inf")
            for seg in acoustic_segments:
                if seg["start_sec"] - 2.5 <= t_sec <= seg["end_sec"] + 2.5:
                    mid = (seg["start_sec"] + seg["end_sec"]) / 2.0
                    dist = abs(t_sec - mid)
                    if dist < best_dist:
                        best_dist = dist
                        matched_seg = seg

        if not matched_seg:
            seg_idx = min(len(acoustic_segments) - 1, int(idx * len(acoustic_segments) / max(len(turns), 1)))
            matched_seg = acoustic_segments[seg_idx]

        segment_hits.append(matched_seg)
        cur_spk = (t.speaker or "").strip()
        if matched_seg.get("matched_profile") and cur_spk:
            votes_by_turn_spk.setdefault(cur_spk, {})
            prof = str(matched_seg["matched_profile"])
            votes_by_turn_spk[cur_spk][prof] = votes_by_turn_spk[cur_spk].get(prof, 0) + 1

    # Propagate majority-voted enrolled voiceprint to all turns sharing that Gemini speaker label
    majority_profile_for_spk: Dict[str, str] = {}
    for cur_spk, counts in votes_by_turn_spk.items():
        top_prof, top_cnt = max(counts.items(), key=lambda x: x[1])
        total_for_spk = sum(1 for t in turns if (t.speaker or "").strip() == cur_spk)
        if top_cnt * 2 >= max(1, total_for_spk) or top_cnt >= 2:
            majority_profile_for_spk[cur_spk] = top_prof

    for idx, t in enumerate(turns):
        matched_seg = segment_hits[idx] or acoustic_segments[0]
        cur_spk = (t.speaker or "").strip()
        is_generic = _is_generic_speaker_label(cur_spk)

        if cur_spk in majority_profile_for_spk:
            final_speaker = majority_profile_for_spk[cur_spk]
        elif matched_seg.get("matched_profile"):
            final_speaker = matched_seg["speaker"]
        elif has_native_multi_speaker_turns:
            # Preserve Gemini's native multi-speaker turn separation instead of collapsing turns
            final_speaker = cur_spk or matched_seg["speaker"]
        elif is_generic:
            final_speaker = matched_seg["speaker"]
        else:
            final_speaker = cur_spk

        aligned.append(DiarizedTurn(
            turn_index=t.turn_index,
            speaker=final_speaker,
            timestamp=t.timestamp,
            text=t.text,
        ))
    return aligned


async def _process_uploaded_file_bytes(
    meeting_id: str,
    ws_id: str,
    filename: str,
    content_bytes: bytes,
    meeting_title: str,
    date: str,
    fallback_text: Optional[str] = None,
    client_acoustic_json: Optional[str] = None,
    progress_cb: Optional[Callable[[int, str], None]] = None,
    reported_duration_sec: Optional[float] = None,
) -> MeetingIngestResponse:
    def _report(pct: int, stage: str) -> None:
        if progress_cb:
            progress_cb(pct, stage)

    limits, plan_info, effective_key = _resolve_workspace_execution_policy(ws_id)
    allow_gemini_audio = limits.allow_gemini_audio and bool(effective_key)

    turns: List[DiarizedTurn] = []
    acoustic_segments: List[Dict[str, Any]] = []
    acoustic_clusters: Dict[str, Dict[str, Any]] = {}
    est_audio_sec = 0.0
    biometrics_enabled = db.get_workspace_biometric_policy(ws_id)
    known_profiles = db.get_speaker_profiles(ws_id) if biometrics_enabled else []

    # 1. Audio Formats (.wav, .mp3, .m4a, .webm, .ogg)
    if any(filename.endswith(ext) for ext in [".wav", ".mp3", ".m4a", ".webm", ".ogg"]):
        est_audio_sec = _estimate_audio_seconds(filename, content_bytes, reported_duration_sec)
        _check_audio_quotas(limits, plan_info, est_audio_sec)

        mime = "audio/wav"
        if filename.endswith(".mp3"): mime = "audio/mp3"
        elif filename.endswith(".webm"): mime = "audio/webm"
        elif filename.endswith(".m4a"): mime = "audio/m4a"
        elif filename.endswith(".ogg"): mime = "audio/ogg"

        _report(20, "Matching acoustic voiceprints")
        speaker_chunks: List[Dict[str, Any]] = []
        used_client_vectors = False

        # Fast-path: use pre-computed browser Web Worker 30-d vectors when provided (saves upload size + CPU!)
        if client_acoustic_json:
            try:
                parsed_client = json.loads(client_acoustic_json)
                raw_segs = parsed_client.get("segments") or []
                raw_cls = parsed_client.get("clusters") or {}
                if raw_segs or raw_cls:
                    acoustic_segments, acoustic_clusters, _ = voiceprint_service.match_client_clusters(
                        raw_segs, raw_cls, known_profiles
                    )
                    used_client_vectors = True
            except Exception:
                used_client_vectors = False

        # Fallback: compute acoustic diarization / chunking directly from .wav if browser vectors weren't supplied or Free tier needs chunked STT
        if filename.endswith(".wav") and (not used_client_vectors or not allow_gemini_audio):
            try:
                speaker_chunks, wav_clusters = voiceprint_service.build_speaker_turn_wavs(
                    content_bytes, known_profiles
                )
                if not used_client_vectors:
                    acoustic_segments = speaker_chunks
                    acoustic_clusters = wav_clusters
            except Exception:
                speaker_chunks = []

        _report(45, "Transcribing & separating speakers")
        used_chunked_stt = False
        if allow_gemini_audio:
            try:
                turns = await extractor_service.transcribe_audio_with_gemini(
                    content_bytes,
                    mime,
                    speaker_hints=acoustic_segments or None,
                    api_key_override=effective_key,
                )
            except Exception:
                turns = []

        if (not turns or (len(turns) <= 1 and len(speaker_chunks) >= 3)) and speaker_chunks:
            try:
                chunk_turns = await extractor_service.transcribe_speaker_chunks(speaker_chunks)
                if chunk_turns:
                    turns = chunk_turns
                    used_chunked_stt = True
            except Exception:
                pass

        if not turns:
            try:
                turns = extractor_service.transcribe_audio_bytes(content_bytes)
            except Exception as e_stt:
                if fallback_text and fallback_text.strip():
                    turns = extractor_service.parse_raw_text(fallback_text)
                else:
                    raise HTTPException(status_code=400, detail=f"Audio transcription failed: {str(e_stt)}")

        if acoustic_segments and not used_chunked_stt:
            turns = _align_turns_with_acoustic_segments(turns, acoustic_segments)

        if turns:
            used_speakers_in_order: List[str] = []
            for t in turns:
                if t.speaker and t.speaker not in used_speakers_in_order:
                    used_speakers_in_order.append(t.speaker)
            unknown_remap: Dict[str, str] = {}
            next_num = 1
            for spk in used_speakers_in_order:
                if spk.startswith("Speaker ") and spk[8:].strip().isdigit():
                    unknown_remap[spk] = f"Speaker {next_num}"
                    next_num += 1
            if unknown_remap:
                for t in turns:
                    if t.speaker in unknown_remap:
                        t.speaker = unknown_remap[t.speaker]

            if filename.endswith(".wav") and not used_chunked_stt and not used_client_vectors:
                try:
                    from app.services.voiceprint_service import cosine_similarity
                    turn_clusters = voiceprint_service.extract_clusters_from_turns(content_bytes, turns)
                    if turn_clusters:
                        cluster_profile_remap: Dict[str, str] = {}
                        if known_profiles:
                            for lbl, cinfo in turn_clusters.items():
                                if not lbl.startswith("Speaker "):
                                    continue
                                best_pname = None
                                best_psim = 0.0
                                second_psim = 0.0
                                for prof in known_profiles:
                                    sim = cosine_similarity(cinfo["embedding"], prof.get("embedding", []))
                                    if sim > best_psim:
                                        second_psim = best_psim
                                        best_psim = sim
                                        best_pname = prof["name"]
                                    elif sim > second_psim:
                                        second_psim = sim
                                margin_ok = len(known_profiles) < 2 or (best_psim - second_psim) >= 0.03
                                if best_pname and best_psim >= voiceprint_service.PROFILE_MATCH_THRESHOLD and margin_ok:
                                    cluster_profile_remap[lbl] = best_pname
                                    cinfo["matched_profile_name"] = best_pname
                                    cinfo["confidence"] = round(best_psim, 3)

                        if cluster_profile_remap:
                            final_clusters: Dict[str, Dict[str, Any]] = {}
                            for t in turns:
                                if t.speaker in cluster_profile_remap:
                                    t.speaker = cluster_profile_remap[t.speaker]
                            for lbl, cinfo in turn_clusters.items():
                                mapped_lbl = cluster_profile_remap.get(lbl, lbl)
                                cinfo["speaker_label"] = mapped_lbl
                                final_clusters[mapped_lbl] = cinfo
                            acoustic_clusters = final_clusters
                        else:
                            acoustic_clusters = turn_clusters
                except Exception:
                    pass
            elif acoustic_clusters:
                cleaned_clusters: Dict[str, Dict[str, Any]] = {}
                for old_label, cinfo in acoustic_clusters.items():
                    if old_label in used_speakers_in_order:
                        new_label = unknown_remap.get(old_label, old_label)
                        cinfo_copy = dict(cinfo)
                        cinfo_copy["speaker_label"] = new_label
                        cleaned_clusters[new_label] = cinfo_copy
                acoustic_clusters = cleaned_clusters

    # 2. WebVTT (.vtt)
    elif filename.endswith(".vtt"):
        text = content_bytes.decode("utf-8", errors="ignore")
        turns = extractor_service.parse_vtt(text)

    # 3. SubRip (.srt)
    elif filename.endswith(".srt"):
        text = content_bytes.decode("utf-8", errors="ignore")
        turns = extractor_service.parse_srt(text)

    # 4. JSON (.json)
    elif filename.endswith(".json"):
        text = content_bytes.decode("utf-8", errors="ignore")
        try:
            data = json.loads(text)
            if isinstance(data, list):
                turns = [DiarizedTurn(**t) for t in data]
            elif isinstance(data, dict) and "turns" in data:
                turns = [DiarizedTurn(**t) for t in data["turns"]]
                if "meeting_title" in data and not meeting_title:
                    meeting_title = data["meeting_title"]
            else:
                raise ValueError("JSON must be a list of turns or contain a 'turns' key.")
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Invalid JSON transcript: {str(e)}")

    # 5. Plain text / Dialogue (.txt)
    else:
        text = content_bytes.decode("utf-8", errors="ignore")
        turns = extractor_service.parse_raw_text(text)

    if not turns:
        raise HTTPException(status_code=400, detail="Could not parse any speaker turns from uploaded file.")

    _report(80, "Extracting decisions, actions & conflict audit")
    result = await _process_turns_and_audit(meeting_id, meeting_title, date, turns, workspace_id=ws_id)
    if acoustic_clusters:
        db.save_meeting_speaker_clusters(meeting_id, ws_id, acoustic_clusters)
    db.record_workspace_usage(ws_id, audio_seconds=est_audio_sec, meetings_delta=1)
    return result


@router.post("/upload", response_model=MeetingIngestResponse)
async def upload_meeting_file(
    file: UploadFile = File(...),
    meeting_title: str = Form(...),
    date: str = Form(...),
    fallback_text: Optional[str] = Form(None),
    client_acoustic_json: Optional[str] = Form(None),
    audio_duration_sec: Optional[float] = Form(None),
    x_workspace_id: Optional[str] = Header("ws_default"),
    authorization: Optional[str] = Header(None),
):
    meeting_id = f"meet_{uuid.uuid4().hex[:8]}"
    ws_id = _resolve_ws_id(x_workspace_id)
    _authorize_workspace(ws_id, authorization)
    filename = (file.filename or "").lower()
    content_bytes = await file.read()
    if len(content_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Uploaded file exceeds the 25 MB limit.")

    return await _process_uploaded_file_bytes(
        meeting_id=meeting_id,
        ws_id=ws_id,
        filename=filename,
        content_bytes=content_bytes,
        meeting_title=meeting_title,
        date=date,
        fallback_text=fallback_text,
        client_acoustic_json=client_acoustic_json,
        reported_duration_sec=audio_duration_sec,
    )


async def _run_async_upload_job(
    job_id: str,
    meeting_id: str,
    ws_id: str,
    filename: str,
    content_bytes: bytes,
    meeting_title: str,
    date: str,
    fallback_text: Optional[str],
    client_acoustic_json: Optional[str],
    reported_duration_sec: Optional[float] = None,
) -> None:
    try:
        def _progress(pct: int, stage: str) -> None:
            db.update_ingest_job(job_id, "processing", pct, stage, meeting_id=meeting_id)

        db.update_ingest_job(job_id, "processing", 15, "Starting pipeline", meeting_id=meeting_id)
        await _process_uploaded_file_bytes(
            meeting_id=meeting_id,
            ws_id=ws_id,
            filename=filename,
            content_bytes=content_bytes,
            meeting_title=meeting_title,
            date=date,
            fallback_text=fallback_text,
            client_acoustic_json=client_acoustic_json,
            progress_cb=_progress,
            reported_duration_sec=reported_duration_sec,
        )
        db.update_ingest_job(job_id, "completed", 100, "Completed", meeting_id=meeting_id)
    except HTTPException as he:
        db.update_ingest_job(job_id, "failed", 100, "Failed", error=str(he.detail))
    except Exception as exc:
        db.update_ingest_job(job_id, "failed", 100, "Failed", error=str(exc))


@router.post("/upload-async", response_model=IngestJobStatusResponse, status_code=status.HTTP_202_ACCEPTED)
async def upload_meeting_file_async(
    file: UploadFile = File(...),
    meeting_title: str = Form(...),
    date: str = Form(...),
    fallback_text: Optional[str] = Form(None),
    client_acoustic_json: Optional[str] = Form(None),
    audio_duration_sec: Optional[float] = Form(None),
    x_workspace_id: Optional[str] = Header("ws_default"),
    authorization: Optional[str] = Header(None),
):
    ws_id = _resolve_ws_id(x_workspace_id)
    _authorize_workspace(ws_id, authorization)
    filename = (file.filename or "").lower()
    content_bytes = await file.read()
    if len(content_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Uploaded file exceeds the 25 MB limit.")

    if any(filename.endswith(ext) for ext in [".wav", ".mp3", ".m4a", ".webm", ".ogg"]):
        limits, plan_info, _ = _resolve_workspace_execution_policy(ws_id)
        est_sec = _estimate_audio_seconds(filename, content_bytes, audio_duration_sec)
        _check_audio_quotas(limits, plan_info, est_sec)

    job_id = f"job_{uuid.uuid4().hex[:10]}"
    meeting_id = f"meet_{uuid.uuid4().hex[:8]}"
    db.create_ingest_job(job_id, ws_id, "Queued for processing")

    task = asyncio.create_task(
        _run_async_upload_job(
            job_id=job_id,
            meeting_id=meeting_id,
            ws_id=ws_id,
            filename=filename,
            content_bytes=content_bytes,
            meeting_title=meeting_title,
            date=date,
            fallback_text=fallback_text,
            client_acoustic_json=client_acoustic_json,
            reported_duration_sec=audio_duration_sec,
        )
    )
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)

    return IngestJobStatusResponse(
        job_id=job_id,
        workspace_id=ws_id,
        status="queued",
        progress_pct=5,
        stage="Queued for processing",
        meeting_id=meeting_id,
    )


@router.get("/jobs/{job_id}", response_model=IngestJobStatusResponse)
async def get_ingest_job_status(
    job_id: str,
    x_workspace_id: Optional[str] = Header("ws_default"),
    authorization: Optional[str] = Header(None),
):
    ws_id = _resolve_ws_id(x_workspace_id)
    _authorize_workspace(ws_id, authorization)
    job = db.get_ingest_job(job_id, ws_id)
    if not job:
        raise HTTPException(status_code=404, detail="Ingest job not found in this workspace.")

    result = None
    if job["status"] == "completed" and job.get("meeting_id"):
        try:
            result = await get_meeting_details(job["meeting_id"])
        except Exception:
            result = None

    return IngestJobStatusResponse(
        job_id=job["id"],
        workspace_id=job["workspace_id"],
        status=job["status"],
        progress_pct=int(job.get("progress_pct") or 0),
        stage=job.get("stage") or "Processing",
        meeting_id=job.get("meeting_id"),
        error=job.get("error"),
        result=result,
    )


@router.get("/capabilities")
async def get_meeting_capabilities(
    x_workspace_id: Optional[str] = Header("ws_default"),
    authorization: Optional[str] = Header(None),
):
    ws_id = _resolve_ws_id(x_workspace_id)
    _authorize_workspace(ws_id, authorization)
    limits, plan_info, effective_key = _resolve_workspace_execution_policy(ws_id)
    return {
        "gemini_audio_enabled": bool(limits.allow_gemini_audio and effective_key),
        "gemini_llm_enabled": bool(limits.allow_gemini_llm and effective_key),
        "max_upload_mb": int(MAX_UPLOAD_BYTES / (1024 * 1024)),
        "chunk_window_sec": limits.chunk_window_sec,
        "plan_tier": limits.tier,
        "max_single_audio_seconds": limits.max_single_audio_seconds,
        "max_audio_minutes_per_month": limits.max_audio_minutes_per_month,
        "audio_minutes_used_this_month": float(plan_info.get("audio_minutes_used_this_month") or 0.0),
        "max_voiceprint_profiles": limits.max_voiceprint_profiles,
    }

@router.post("/transcribe-chunk")
async def transcribe_audio_chunk(
    file: UploadFile = File(...),
    offset_sec: float = Form(0.0),
    speaker_hints_json: Optional[str] = Form(None),
    audio_duration_sec: Optional[float] = Form(None),
    x_workspace_id: Optional[str] = Header("ws_default"),
    authorization: Optional[str] = Header(None),
):
    """
    Transcribe a windowed audio slice (<= 5 min) cleanly in parallel for multi-hour recordings.
    Offsets timestamps by `offset_sec` and aligns speakers against global workspace hints.
    """
    ws_id = _resolve_ws_id(x_workspace_id)
    _authorize_workspace(ws_id, authorization)
    limits, plan_info, effective_key = _resolve_workspace_execution_policy(ws_id)

    filename = (file.filename or "").lower()
    content_bytes = await file.read()
    if len(content_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Audio chunk exceeds the 25 MB limit.")

    est_chunk_sec = _estimate_audio_seconds(filename, content_bytes, audio_duration_sec)
    _check_audio_quotas(limits, plan_info, est_chunk_sec)

    mime = "audio/wav"
    if filename.endswith(".mp3"): mime = "audio/mp3"
    elif filename.endswith(".webm"): mime = "audio/webm"
    elif filename.endswith(".m4a"): mime = "audio/m4a"
    elif filename.endswith(".ogg"): mime = "audio/ogg"

    local_hints: List[Dict[str, Any]] = []
    if speaker_hints_json:
        try:
            raw_hints = json.loads(speaker_hints_json)
            for h in raw_hints:
                # Shift global timestamps into chunk-local seconds
                s_loc = max(0.0, float(h.get("start_sec") or 0.0) - offset_sec)
                e_loc = max(0.0, float(h.get("end_sec") or 0.0) - offset_sec)
                if e_loc > s_loc:
                    local_hints.append({
                        "start_sec": s_loc,
                        "end_sec": e_loc,
                        "speaker": h.get("speaker") or "Speaker 1",
                        "matched_profile": h.get("matched_profile"),
                    })
        except Exception:
            local_hints = []

    turns: List[DiarizedTurn] = []
    if limits.allow_gemini_audio and effective_key:
        try:
            turns = await extractor_service.transcribe_audio_with_gemini(
                content_bytes,
                mime,
                speaker_hints=local_hints or None,
                api_key_override=effective_key,
            )
        except Exception:
            turns = []

    if not turns:
        if filename.endswith(".wav"):
            biometrics_enabled = db.get_workspace_biometric_policy(ws_id)
            known_profiles = db.get_speaker_profiles(ws_id) if biometrics_enabled else []
            chunks, _ = voiceprint_service.build_speaker_turn_wavs(content_bytes, known_profiles)
            if chunks:
                turns = await extractor_service.transcribe_speaker_chunks(chunks)
        if not turns:
            try:
                turns = extractor_service.transcribe_audio_bytes(content_bytes)
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"Chunk transcription failed: {str(exc)}")

    if local_hints and turns:
        turns = _align_turns_with_acoustic_segments(turns, local_hints)

    # Shift chunk-local MM:SS timestamps by offset_sec into global meeting timeline
    offset_turns: List[Dict[str, Any]] = []
    for idx, t in enumerate(turns):
        loc_sec = _parse_ts_seconds(t.timestamp)
        global_sec = max(0.0, (loc_sec if loc_sec is not None else 0.0) + offset_sec)
        mins = int(global_sec // 60)
        secs = int(global_sec % 60)
        offset_turns.append({
            "turn_index": idx,
            "speaker": t.speaker,
            "timestamp": f"{mins:02d}:{secs:02d}",
            "text": t.text,
        })

    db.record_workspace_usage(ws_id, audio_seconds=est_chunk_sec, meetings_delta=0)
    return {"turns": offset_turns, "offset_sec": offset_sec}

@router.post("/speakers/match")
async def match_client_voiceprints(
    payload: ClientVoiceMatchRequest,
    x_workspace_id: Optional[str] = Header("ws_default"),
    authorization: Optional[str] = Header(None),
):
    """
    Zero-audio endpoint: receives browser-computed 30-d voiceprint clusters & segments JSON (~2 KB)
    and matches them against saved workspace profiles in <2ms.
    """
    ws_id = _resolve_ws_id(x_workspace_id)
    _authorize_workspace(ws_id, authorization)
    biometrics_enabled = db.get_workspace_biometric_policy(ws_id)
    known_profiles = db.get_speaker_profiles(ws_id) if biometrics_enabled else []

    raw_segs = [s.model_dump() for s in payload.segments]
    raw_cls = {k: v.model_dump() for k, v in payload.clusters.items()}
    matched_segs, matched_cls, _ = voiceprint_service.match_client_clusters(raw_segs, raw_cls, known_profiles)

    speakers_summary = [
        {
            "speaker_label": info["speaker_label"],
            "sample_count": info["sample_count"],
            "total_duration_sec": round(float(info["total_duration_sec"] or 0.0), 1),
            "matched_profile_name": info.get("matched_profile_name"),
            "confidence": round(float(info.get("confidence") or 0.0), 3),
        }
        for info in matched_cls.values()
    ]
    return {
        "segments": matched_segs,
        "speakers": speakers_summary,
        "enrolled_profiles_count": len(known_profiles),
        "voiceprints_enabled": biometrics_enabled,
    }


@router.get("/speakers/policy")
async def get_biometric_policy(
    x_workspace_id: Optional[str] = Header("ws_default"),
    authorization: Optional[str] = Header(None),
):
    ws_id = _resolve_ws_id(x_workspace_id)
    _authorize_workspace(ws_id, authorization)
    return {
        "workspace_id": ws_id,
        "voiceprints_enabled": db.get_workspace_biometric_policy(ws_id),
    }


@router.patch("/speakers/policy")
async def update_biometric_policy(
    payload: BiometricPolicyUpdateRequest,
    x_workspace_id: Optional[str] = Header("ws_default"),
    authorization: Optional[str] = Header(None),
):
    ws_id = _resolve_ws_id(x_workspace_id)
    _authorize_workspace(ws_id, authorization)
    db.set_workspace_biometric_policy(ws_id, payload.voiceprints_enabled, purge_existing=payload.purge_existing)
    return {
        "status": "success",
        "workspace_id": ws_id,
        "voiceprints_enabled": payload.voiceprints_enabled,
        "purged_existing": bool(not payload.voiceprints_enabled and payload.purge_existing),
    }

@router.post("/speakers/analyze")
async def analyze_audio_speakers(
    file: UploadFile = File(...),
    x_workspace_id: Optional[str] = Header("ws_default"),
    authorization: Optional[str] = Header(None),
):
    """
    Fast, read-only acoustic voiceprint analysis on an uploaded WAV audio clip.
    Identifies enrolled workspace speakers and clusters unknown voices sequentially
    without creating a meeting record or calling external LLMs.
    """
    ws_id = _resolve_ws_id(x_workspace_id)
    _authorize_workspace(ws_id, authorization)
    filename = (file.filename or "").lower()
    content_bytes = await file.read()
    if len(content_bytes) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Uploaded file exceeds the 25 MB limit.")
    if not filename.endswith(".wav"):
        raise HTTPException(
            status_code=400,
            detail="Voice analyzer expects a PCM WAV stream (client-side WebAudio conversion handles .mp3/.webm/.m4a/.ogg automatically).",
        )

    known_profiles = db.get_speaker_profiles(ws_id)
    try:
        segments, clusters = voiceprint_service.diarize_and_identify_wav(content_bytes, known_profiles)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Could not decode audio stream: {str(e)}")

    speakers_summary = [
        {
            "speaker_label": info["speaker_label"],
            "sample_count": info["sample_count"],
            "total_duration_sec": round(float(info["total_duration_sec"] or 0.0), 1),
            "matched_profile_name": info.get("matched_profile_name"),
            "confidence": round(float(info.get("confidence") or 0.0), 3),
        }
        for info in clusters.values()
    ]
    return {
        "segments": segments,
        "speakers": speakers_summary,
        "enrolled_profiles_count": len(known_profiles),
    }

@router.get("/speakers/profiles")
async def list_workspace_speaker_profiles(
    x_workspace_id: Optional[str] = Header("ws_default"),
    authorization: Optional[str] = Header(None),
):
    ws_id = _resolve_ws_id(x_workspace_id)
    _authorize_workspace(ws_id, authorization)
    profiles = db.get_speaker_profiles(ws_id)
    return [
        {
            "id": p["id"],
            "name": p["name"],
            "sample_count": p["sample_count"],
            "total_duration_sec": round(float(p["total_duration_sec"] or 0.0), 1),
            "updated_at": p.get("updated_at"),
        }
        for p in profiles
    ]

@router.delete("/speakers/profiles/{profile_id}")
async def delete_workspace_speaker_profile(
    profile_id: str,
    x_workspace_id: Optional[str] = Header("ws_default"),
    authorization: Optional[str] = Header(None),
):
    ws_id = _resolve_ws_id(x_workspace_id)
    _authorize_workspace(ws_id, authorization)
    deleted = db.delete_speaker_profile(ws_id, profile_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Speaker voiceprint profile not found.")
    return {"status": "success", "message": "Voiceprint profile permanently deleted."}

@router.get("", response_model=List[Dict[str, Any]])
async def list_meetings(
    x_workspace_id: Optional[str] = Header("ws_default"),
    authorization: Optional[str] = Header(None),
):
    ws_id = _resolve_ws_id(x_workspace_id)
    _authorize_workspace(ws_id, authorization)
    return db.list_meetings(workspace_id=ws_id)

@router.get("/{meeting_id}/speakers")
async def get_meeting_speakers(
    meeting_id: str,
    x_workspace_id: Optional[str] = Header("ws_default"),
    authorization: Optional[str] = Header(None),
):
    ws_id = _resolve_ws_id(x_workspace_id)
    _authorize_workspace(ws_id, authorization)
    meeting = db.get_meeting(meeting_id, workspace_id=ws_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found in this workspace.")

    clusters = db.get_meeting_speaker_clusters(meeting_id, ws_id)
    cluster_by_label = {c["speaker_label"]: c for c in clusters}
    profiles = db.get_speaker_profiles(ws_id)
    profile_names = {p["name"].lower() for p in profiles}

    seen: Dict[str, Dict[str, Any]] = {}
    for t in meeting["turns"]:
        raw_spk = (t.get("speaker") or "").strip()
        if not raw_spk:
            continue
        base_spk = raw_spk.split("(")[0].strip()
        if base_spk not in seen:
            cl = cluster_by_label.get(base_spk) or cluster_by_label.get(raw_spk)
            seen[base_spk] = {
                "speaker_label": base_spk,
                "turn_count": 0,
                "has_voiceprint_cluster": bool(cl and cl.get("embedding")),
                "enrolled": base_spk.lower() in profile_names,
                "matched_profile_name": cl.get("matched_profile_name") if cl else (base_spk if base_spk.lower() in profile_names else None),
                "confidence": cl.get("confidence", 0.0) if cl else 0.0,
                "duration_sec": round(float(cl.get("total_duration_sec", 0.0)), 1) if cl else 0.0,
            }
        seen[base_spk]["turn_count"] += 1

    return {
        "meeting_id": meeting_id,
        "speakers": list(seen.values()),
        "enrolled_profiles": [
            {
                "id": p["id"],
                "name": p["name"],
                "sample_count": p["sample_count"],
                "total_duration_sec": round(float(p["total_duration_sec"] or 0.0), 1),
            }
            for p in profiles
        ],
    }

@router.post("/{meeting_id}/speakers/rename")
async def rename_meeting_speaker_endpoint(
    meeting_id: str,
    payload: SpeakerRenameRequest,
    x_workspace_id: Optional[str] = Header("ws_default"),
    authorization: Optional[str] = Header(None),
):
    ws_id = _resolve_ws_id(x_workspace_id)
    _authorize_workspace(ws_id, authorization)
    clean_new_speaker = re.sub(r"[\r\n\t<>]", "", payload.new_speaker).strip()
    if not clean_new_speaker or not any(ch.isalnum() for ch in clean_new_speaker):
        raise HTTPException(status_code=400, detail="A valid non-empty speaker name is required.")
    if payload.save_voiceprint and not payload.consent_accepted:
        raise HTTPException(
            status_code=400,
            detail="Explicit biometric voiceprint consent is required before saving a voiceprint.",
        )
    if payload.save_voiceprint and not db.get_workspace_biometric_policy(ws_id):
        raise HTTPException(
            status_code=403,
            detail="Biometric voiceprint storage is disabled by your workspace policy.",
        )

    meeting = db.get_meeting(meeting_id, workspace_id=ws_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found in this workspace.")

    cluster_info = db.rename_meeting_speaker(
        meeting_id=meeting_id,
        workspace_id=ws_id,
        old_speaker=payload.old_speaker,
        new_speaker=clean_new_speaker,
    )
    db.merge_or_rename_person(ws_id, payload.old_speaker, clean_new_speaker)

    # Re-evaluate action conflicts (OWNER_DISPUTE / DEPENDENCY_DEADLOCK) after speaker rename
    meeting_actions = db.get_action_items_by_meeting(meeting_id)
    historical_actions = [
        a for a in db.get_all_active_tasks(workspace_id=ws_id)
        if a.get("meeting_id") != meeting_id
    ]
    refreshed_action_conflicts = audit_service.audit_action_conflicts(
        candidate_actions=meeting_actions,
        historical_actions=historical_actions,
        meeting_id=meeting_id,
        meeting_date=meeting.get("date"),
        people_profiles=db.get_workspace_people(ws_id),
    )
    db.replace_meeting_action_conflicts(
        meeting_id=meeting_id,
        workspace_id=ws_id,
        new_conflicts=[c.model_dump() for c in refreshed_action_conflicts],
    )

    enrolled_profile = None
    if payload.save_voiceprint and cluster_info and cluster_info.get("embedding"):
        limits, _, _ = _resolve_workspace_execution_policy(ws_id)
        existing_profiles = db.get_speaker_profiles(ws_id)
        existing_names = {p["name"].strip().lower() for p in existing_profiles}
        if clean_new_speaker.lower() not in existing_names and len(existing_profiles) >= limits.max_voiceprint_profiles:
            raise HTTPException(
                status_code=402,
                detail=(
                    f"{limits.display_name} plan supports up to {limits.max_voiceprint_profiles} enrolled "
                    f"voiceprints. Remove an unused profile or upgrade to Pro/Max."
                ),
            )
        enrolled_profile = db.upsert_speaker_profile(
            workspace_id=ws_id,
            name=clean_new_speaker,
            embedding=cluster_info["embedding"],
            duration_sec=cluster_info.get("total_duration_sec", 0.0),
            sample_count=cluster_info.get("sample_count", 1),
            source_meeting_id=meeting_id,
        )

    updated_meeting = _build_meeting_response(meeting_id, db.get_meeting(meeting_id, workspace_id=ws_id))
    return {
        "status": "success",
        "enrolled_voiceprint": bool(enrolled_profile),
        "meeting": updated_meeting,
    }


def _build_meeting_response(meeting_id: str, meeting: Dict[str, Any]) -> MeetingIngestResponse:

    decisions = [ExtractedDecision(**d) for d in db.get_decisions_by_meeting(meeting_id)]
    open_decisions = [OpenDecision(**o) for o in db.get_open_decisions_by_meeting(meeting_id)]
    actions = [ExtractedActionItem(**a) for a in db.get_action_items_by_meeting(meeting_id)]
    conflicts = [ConflictRecord(**c) for c in db.get_conflicts_by_meeting(meeting_id)]
    turns = [DiarizedTurn(**t) for t in meeting["turns"]]

    # Fetch Action Lifecycle Updates for this meeting session
    hist_events = db.get_action_history_by_meeting(meeting_id)
    action_updates: List[ActionLifecycleUpdate] = []
    seen_action_ids = set()

    def _find_turn_for_update(quote_or_summary: str, speaker_name: str, assignee_name: str) -> int:
        if not turns:
            return 0
        q = (quote_or_summary or "").lower().strip()
        if len(q) > 5:
            for t in turns:
                if q in t.text.lower() or t.text.lower() in q:
                    return t.turn_index
        spk = (speaker_name or "").lower().strip()
        asg = (assignee_name or "").lower().strip()
        for t in turns:
            if spk and spk in t.speaker.lower():
                return t.turn_index
            if asg and (asg in t.speaker.lower() or asg in t.text.lower()):
                return t.turn_index
        return 0

    for h in reversed(hist_events):
        if h["event_type"] in ["COMPLETED", "HANDED_OFF", "MODIFIED", "PROGRESS"]:
            if h["action_id"] in seen_action_ids:
                continue
            seen_action_ids.add(h["action_id"])
            resolved_turn = _find_turn_for_update(
                h.get("verbatim_quote") or h.get("change_summary", ""),
                h.get("speaker") or "",
                h.get("assignee") or ""
            )
            action_updates.append(ActionLifecycleUpdate(
                id=h["id"],
                action_id=h["action_id"],
                task=h.get("task_title") or "Deliverable Update",
                update_type=h["event_type"],
                speaker=h.get("speaker") or h["assignee"],
                assignee=h["assignee"],
                previous_assignee=h.get("previous_assignee"),
                details=h.get("change_summary", ""),
                turn_index=resolved_turn,
                verbatim_quote=h.get("verbatim_quote") or h.get("change_summary", "")
            ))

    # Also include any tasks marked as closed_in_meeting_id
    closed_tasks = db.get_actions_closed_in_meeting(meeting_id)
    for ct in closed_tasks:
        if ct["id"] not in seen_action_ids:
            seen_action_ids.add(ct["id"])
            resolved_ct_turn = _find_turn_for_update(
                ct.get("verbatim_quote") or ct.get("task", ""),
                ct.get("assignee") or "",
                ct.get("assignee") or ""
            )
            action_updates.append(ActionLifecycleUpdate(
                id=f"upd_{ct['id']}",
                action_id=ct["id"],
                task=ct["task"],
                update_type="COMPLETED",
                speaker=ct.get("assignee", "Engineering"),
                assignee=ct.get("assignee", "Engineering"),
                details="Completed and closed in this meeting session.",
                turn_index=ct.get("turn_index") if ct.get("turn_index") is not None and ct.get("turn_index") != 0 else resolved_ct_turn,
                verbatim_quote=ct.get("verbatim_quote", "")
            ))

    unresolved_count = sum(1 for c in conflicts if not c.resolved)
    brief_data = meeting.get("brief")
    meeting_brief = (
        MeetingBrief(**brief_data)
        if brief_data
        else extractor_service.build_meeting_brief(
            title=meeting["title"],
            date=meeting["date"],
            turns=turns,
            decisions=decisions,
            open_decisions=open_decisions,
            action_items=actions,
            action_updates=action_updates,
            conflicts=conflicts,
        )
    )

    return MeetingIngestResponse(
        meeting_id=meeting_id,
        meeting_title=meeting["title"],
        date=meeting["date"],
        status=meeting.get("status", "STAGED"),
        turns=turns,
        decisions=decisions,
        open_decisions=open_decisions,
        action_items=actions,
        action_updates=action_updates,
        conflicts=conflicts,
        has_conflicts=len(conflicts) > 0,
        unresolved_conflict_count=unresolved_count,
        meeting_brief=meeting_brief,
    )


@router.get("/{meeting_id}", response_model=MeetingIngestResponse)
async def get_meeting_details(
    meeting_id: str,
    x_workspace_id: Optional[str] = Header(None),
    authorization: Optional[str] = Header(None),
):
    meeting = db.get_meeting(meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found")

    owner_ws = meeting.get("workspace_id") or "ws_default"
    if isinstance(x_workspace_id, str) and x_workspace_id.strip() and x_workspace_id.strip() != owner_ws:
        raise HTTPException(status_code=403, detail="Access denied to requested workspace.")
    _authorize_workspace(owner_ws, authorization)
    return _build_meeting_response(meeting_id, meeting)

@router.delete("/{meeting_id}")
async def delete_meeting(
    meeting_id: str,
    x_workspace_id: Optional[str] = Header("ws_default"),
    authorization: Optional[str] = Header(None),
):
    ws_id = _resolve_ws_id(x_workspace_id)
    _authorize_workspace(ws_id, authorization)
    meeting = db.get_meeting(meeting_id, workspace_id=ws_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found in this workspace.")
    db.delete_meeting(meeting_id, workspace_id=ws_id)
    return {"status": "success", "message": f"Meeting '{meeting['title']}' and its exclusive voiceprints deleted successfully."}

@router.get("/memory/ledger")
async def get_decision_ledger(
    x_workspace_id: Optional[str] = Header("ws_default"),
    authorization: Optional[str] = Header(None),
):
    ws_id = _resolve_ws_id(x_workspace_id)
    _authorize_workspace(ws_id, authorization)
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
        SELECT d.*, m.title as meeting_title, m.date as meeting_date 
        FROM decisions d 
        JOIN meetings m ON d.meeting_id = m.id 
        WHERE d.workspace_id = ?
        ORDER BY d.created_at DESC
        """, (ws_id,))
        rows = [dict(r) for r in cursor.fetchall()]
        return rows
