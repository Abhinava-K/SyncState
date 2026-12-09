import re
import uuid
import json
from datetime import datetime
from fastapi import APIRouter, HTTPException, UploadFile, File, Form, Header
from typing import List, Dict, Any, Optional
from app.database import db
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
    SpeakerRenameRequest,
)
from app.services.extractor_service import extractor_service
from app.services.memory_service import memory_service
from app.services.audit_service import audit_service
from app.services.voiceprint_service import voiceprint_service

router = APIRouter(prefix="/api/meetings", tags=["Meetings"])

MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB upload limit to prevent OOM on web dynos

def _resolve_ws_id(val: Any) -> str:
    return val if isinstance(val, str) and val.strip() else "ws_default"

def _authorize_workspace(ws_id: str, authorization: Optional[str]) -> Optional[str]:
    """Enforce signed token & workspace membership for non-default workspaces."""
    if ws_id == "ws_default":
        return extract_bearer_user_id(authorization)
    user_id = extract_bearer_user_id(authorization)
    if not user_id:
        raise HTTPException(status_code=401, detail="Authentication required for this workspace.")
    if not db.user_has_workspace_access(user_id, ws_id):
        raise HTTPException(status_code=403, detail="Access denied to requested workspace.")
    return user_id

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
    # 1. Save meeting record
    db.save_meeting(
        meeting_id=meeting_id,
        title=title,
        date=date,
        turns=[t.model_dump() for t in turns],
        workspace_id=workspace_id
    )

    # 2. Extract decisions, new action items, and lifecycle updates
    decisions, action_items, action_updates = await extractor_service.extract_items(turns, meeting_id)

    # 3. Vector embedding & Cross-meeting decision audit
    all_conflicts: List[ConflictRecord] = []
    decisions_to_store = []

    for dec in decisions:
        dec_dict = dec.model_dump()
        embed_text = f"Topic: {dec.topic}. Statement: {dec.statement}"
        dec_dict["embedding"] = await memory_service.get_embedding(embed_text)
        decisions_to_store.append(dec_dict)

        # Retrieve similar historical decisions from past meetings in this workspace
        similar_past = await memory_service.search_similar_decisions(
            topic=dec.topic,
            statement=dec.statement,
            exclude_meeting_id=meeting_id,
            top_k=3,
            threshold=0.50,
            workspace_id=workspace_id
        )

        if similar_past:
            conflicts = await audit_service.audit_decision_conflicts(
                candidate_decision=dec_dict,
                historical_matches=similar_past,
                meeting_id=meeting_id
            )
            all_conflicts.extend(conflicts)

    # 4. Action Item Cross-Meeting Architectural Collisions (Dependency Deadlocks & Owner Disputes)
    past_tasks = db.get_all_active_tasks(workspace_id=workspace_id)
    candidate_action_dicts = [a.model_dump() for a in action_items]
    action_conflicts = audit_service.audit_action_conflicts(
        candidate_actions=candidate_action_dicts,
        historical_actions=past_tasks,
        meeting_id=meeting_id
    )
    all_conflicts.extend(action_conflicts)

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

    # 6. Save Decisions & New Actions to Database
    db.save_decisions(decisions_to_store, workspace_id=workspace_id)
    db.save_action_items(candidate_action_dicts, workspace_id=workspace_id)
    if all_conflicts:
        db.save_conflicts([c.model_dump() for c in all_conflicts], workspace_id=workspace_id)

    unresolved_count = sum(1 for c in all_conflicts if not c.resolved)

    return MeetingIngestResponse(
        meeting_id=meeting_id,
        meeting_title=title,
        date=date,
        turns=turns,
        decisions=decisions,
        action_items=action_items,
        action_updates=action_updates,
        conflicts=all_conflicts,
        has_conflicts=len(all_conflicts) > 0,
        unresolved_conflict_count=unresolved_count
    )

@router.post("/ingest", response_model=MeetingIngestResponse)
async def ingest_meeting(
    payload: TranscriptIngestRequest,
    x_workspace_id: Optional[str] = Header("ws_default")
):
    meeting_id = f"meet_{uuid.uuid4().hex[:8]}"
    ws_id = x_workspace_id or "ws_default"

    if payload.turns and len(payload.turns) > 0:
        turns = payload.turns
    elif payload.raw_text:
        turns = extractor_service.parse_raw_text(payload.raw_text)
    else:
        raise HTTPException(status_code=400, detail="Either 'turns' or 'raw_text' must be provided.")

    return await _process_turns_and_audit(meeting_id, payload.meeting_title, payload.date, turns, workspace_id=ws_id)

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


@router.post("/upload", response_model=MeetingIngestResponse)
async def upload_meeting_file(
    file: UploadFile = File(...),
    meeting_title: str = Form(...),
    date: str = Form(...),
    fallback_text: Optional[str] = Form(None),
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

    turns: List[DiarizedTurn] = []
    acoustic_segments: List[Dict[str, Any]] = []
    acoustic_clusters: Dict[str, Dict[str, Any]] = {}

    # 1. Audio Formats (.wav, .mp3, .m4a, .webm, .ogg)
    if any(filename.endswith(ext) for ext in [".wav", ".mp3", ".m4a", ".webm", ".ogg"]):
        mime = "audio/wav"
        if filename.endswith(".mp3"): mime = "audio/mp3"
        elif filename.endswith(".webm"): mime = "audio/webm"
        elif filename.endswith(".m4a"): mime = "audio/m4a"
        elif filename.endswith(".ogg"): mime = "audio/ogg"

        # Lightweight pure-Python acoustic diarization + per-speaker turn chunking for .wav
        speaker_chunks: List[Dict[str, Any]] = []
        if filename.endswith(".wav"):
            try:
                known_profiles = db.get_speaker_profiles(ws_id)
                speaker_chunks, acoustic_clusters = voiceprint_service.build_speaker_turn_wavs(
                    content_bytes, known_profiles
                )
                acoustic_segments = speaker_chunks
            except Exception:
                speaker_chunks, acoustic_segments, acoustic_clusters = [], [], {}

        # Prefer Gemini multimodal transcription when configured (supports speaker timeline hints),
        # falling back to chunked SpeechRecognition across every speaker turn so long meetings never truncate.
        used_chunked_stt = False
        if extractor_service.api_key:
            try:
                turns = await extractor_service.transcribe_audio_with_gemini(
                    content_bytes, mime, speaker_hints=acoustic_segments or None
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

        # Normalize unnamed Speaker N labels cleanly starting at Speaker 1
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

            # When Gemini produced clean multi-speaker turns, compute acoustic voiceprint clusters
            # directly aligned to those turn timestamps AND verify against enrolled workspace profiles.
            if filename.endswith(".wav") and not used_chunked_stt:
                try:
                    from app.services.voiceprint_service import cosine_similarity
                    turn_clusters = voiceprint_service.extract_clusters_from_turns(content_bytes, turns)
                    if turn_clusters:
                        profiles = db.get_speaker_profiles(ws_id)
                        cluster_profile_remap: Dict[str, str] = {}
                        if profiles:
                            for lbl, cinfo in turn_clusters.items():
                                if not lbl.startswith("Speaker "):
                                    continue
                                best_pname = None
                                best_psim = 0.0
                                second_psim = 0.0
                                for prof in profiles:
                                    sim = cosine_similarity(cinfo["embedding"], prof.get("embedding", []))
                                    if sim > best_psim:
                                        second_psim = best_psim
                                        best_psim = sim
                                        best_pname = prof["name"]
                                    elif sim > second_psim:
                                        second_psim = sim
                                margin_ok = len(profiles) < 2 or (best_psim - second_psim) >= 0.03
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

    result = await _process_turns_and_audit(meeting_id, meeting_title, date, turns, workspace_id=ws_id)
    if acoustic_clusters:
        db.save_meeting_speaker_clusters(meeting_id, ws_id, acoustic_clusters)
    return result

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
async def list_meetings(x_workspace_id: Optional[str] = Header("ws_default")):
    ws_id = _resolve_ws_id(x_workspace_id)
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

    meeting = db.get_meeting(meeting_id, workspace_id=ws_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found in this workspace.")

    cluster_info = db.rename_meeting_speaker(
        meeting_id=meeting_id,
        workspace_id=ws_id,
        old_speaker=payload.old_speaker,
        new_speaker=clean_new_speaker,
    )

    enrolled_profile = None
    if payload.save_voiceprint and cluster_info and cluster_info.get("embedding"):
        enrolled_profile = db.upsert_speaker_profile(
            workspace_id=ws_id,
            name=clean_new_speaker,
            embedding=cluster_info["embedding"],
            duration_sec=cluster_info.get("total_duration_sec", 0.0),
            sample_count=cluster_info.get("sample_count", 1),
            source_meeting_id=meeting_id,
        )

    updated_meeting = await get_meeting_details(meeting_id)
    return {
        "status": "success",
        "enrolled_voiceprint": bool(enrolled_profile),
        "meeting": updated_meeting,
    }

@router.get("/{meeting_id}", response_model=MeetingIngestResponse)
async def get_meeting_details(meeting_id: str):
    meeting = db.get_meeting(meeting_id)
    if not meeting:
        raise HTTPException(status_code=404, detail="Meeting not found")

    decisions = [ExtractedDecision(**d) for d in db.get_decisions_by_meeting(meeting_id)]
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

    return MeetingIngestResponse(
        meeting_id=meeting_id,
        meeting_title=meeting["title"],
        date=meeting["date"],
        turns=turns,
        decisions=decisions,
        action_items=actions,
        action_updates=action_updates,
        conflicts=conflicts,
        has_conflicts=len(conflicts) > 0,
        unresolved_conflict_count=unresolved_count
    )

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
async def get_decision_ledger(x_workspace_id: Optional[str] = Header("ws_default")):
    ws_id = _resolve_ws_id(x_workspace_id)
    with db.get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
        SELECT d.*, m.title as meeting_title, m.date as meeting_date 
        FROM decisions d 
        JOIN meetings m ON d.meeting_id = m.id 
        WHERE d.workspace_id = ? OR d.workspace_id = 'ws_default'
        ORDER BY d.created_at DESC
        """, (ws_id,))
        rows = [dict(r) for r in cursor.fetchall()]
        return rows
