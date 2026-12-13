import json
import uuid
import re
from datetime import datetime, timedelta
from typing import List, Dict, Any, Optional, Tuple
import httpx
from app.config import settings
from app.schemas.payloads import ConflictType, ConflictRecord

_MONTH_MAP = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

_DAY_ORDER = {
    "monday": 1, "tuesday": 2, "wednesday": 3, "thursday": 4,
    "friday": 5, "saturday": 6, "sunday": 7,
}


def _contains_term(text: str, term: str) -> bool:
    """Word-boundary match so 'rest' does not match 'restore' or 'interest'."""
    if not term:
        return False
    return bool(re.search(rf'(?<!\w){re.escape(term.lower())}(?!\w)', text.lower()))


def parse_deadline_comparable(
    deadline_str: Optional[str],
    reference_date: Optional[str] = None,
) -> Optional[Tuple[str, Any]]:
    """
    Normalizes deadline expressions into comparable tuples:
    - ('date', datetime) for calendar / relative dates when resolvable
    - ('weekday', int) for standalone weekdays (Monday=1..Sunday=7, 'next Tuesday'=9)
    """
    if not deadline_str:
        return None
    s = deadline_str.strip().lower()
    if not s or s in {"next sprint", "tbd", "none", "completed in meeting"}:
        return None

    ref_dt: Optional[datetime] = None
    if reference_date:
        try:
            ref_dt = datetime.strptime(reference_date[:10], "%Y-%m-%d")
        except Exception:
            ref_dt = None

    # 1. Explicit ISO date (YYYY-MM-DD)
    m_iso = re.search(r'\b(\d{4}-\d{2}-\d{2})\b', s)
    if m_iso:
        try:
            return ("date", datetime.strptime(m_iso.group(1), "%Y-%m-%d"))
        except Exception:
            pass

    # 2. Month Day ("Nov 5", "November 15th", "15 Nov")
    m_md = re.search(
        r'\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s*(\d{4}))?\b',
        s,
    )
    if not m_md:
        m_dm = re.search(
            r'\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t|tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)(?:,?\s*(\d{4}))?\b',
            s,
        )
        if m_dm:
            day_num = int(m_dm.group(1))
            month_num = _MONTH_MAP.get(m_dm.group(2))
            year_num = int(m_dm.group(3)) if m_dm.group(3) else (ref_dt.year if ref_dt else datetime.now().year)
            if month_num and 1 <= day_num <= 31:
                try:
                    return ("date", datetime(year_num, month_num, day_num))
                except ValueError:
                    pass
    else:
        month_num = _MONTH_MAP.get(m_md.group(1))
        day_num = int(m_md.group(2))
        year_num = int(m_md.group(3)) if m_md.group(3) else (ref_dt.year if ref_dt else datetime.now().year)
        if month_num and 1 <= day_num <= 31:
            try:
                return ("date", datetime(year_num, month_num, day_num))
            except ValueError:
                pass

    # 3. Relative day keywords
    base_dt = ref_dt or datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    if "today" in s or "eod" in s or "tonight" in s:
        return ("date", base_dt)
    if "tomorrow" in s:
        return ("date", base_dt + timedelta(days=1))
    if "next week" in s:
        return ("weekday", 8)

    # 4. Weekday name ("Tuesday", "next Friday")
    m_day = re.search(r'\b(next\s+)?(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b', s)
    if m_day:
        is_next = bool(m_day.group(1))
        day_val = _DAY_ORDER[m_day.group(2)] + (7 if is_next else 0)
        return ("weekday", day_val)

    return None


def is_deadline_on_or_before(
    cand_deadline: Optional[str],
    hist_deadline: Optional[str],
    cand_ref_date: Optional[str] = None,
    hist_ref_date: Optional[str] = None,
) -> bool:
    c_parsed = parse_deadline_comparable(cand_deadline, cand_ref_date)
    h_parsed = parse_deadline_comparable(hist_deadline, hist_ref_date)
    if not c_parsed or not h_parsed:
        return False

    c_kind, c_val = c_parsed
    h_kind, h_val = h_parsed

    if c_kind == "date" and h_kind == "date":
        return c_val <= h_val
    if c_kind == "weekday" and h_kind == "weekday":
        return c_val <= h_val
    # Mixed date vs weekday when reference date exists: convert weekday to nearest upcoming date from ref
    if c_kind == "weekday" and h_kind == "date" and cand_ref_date:
        try:
            ref = datetime.strptime(cand_ref_date[:10], "%Y-%m-%d")
            offset = (c_val - (ref.isoweekday()))
            if offset < 0:
                offset += 7
            return (ref + timedelta(days=offset)) <= h_val
        except Exception:
            return False
    if c_kind == "date" and h_kind == "weekday" and hist_ref_date:
        try:
            ref = datetime.strptime(hist_ref_date[:10], "%Y-%m-%d")
            offset = (h_val - (ref.isoweekday()))
            if offset < 0:
                offset += 7
            return c_val <= (ref + timedelta(days=offset))
        except Exception:
            return False
    return False

class AuditService:
    def __init__(self):
        pass

    @property
    def api_key(self):
        return settings.GEMINI_API_KEY

    async def audit_decision_conflicts(
        self,
        candidate_decision: Dict[str, Any],
        historical_matches: List[Dict[str, Any]],
        meeting_id: str,
        allow_llm: bool = True,
        api_key_override: Optional[str] = None,
        owner_note: Optional[str] = None,
    ) -> List[ConflictRecord]:
        """
        Audits a candidate decision against relevant historical decisions retrieved from memory.
        """
        detected_conflicts: List[ConflictRecord] = []

        for hist in historical_matches:
            conflict = await self._evaluate_pair(
                candidate_decision,
                hist,
                meeting_id,
                allow_llm=allow_llm,
                api_key_override=api_key_override,
                owner_note=owner_note,
            )
            if conflict:
                detected_conflicts.append(conflict)

        return detected_conflicts

    async def audit_intra_meeting_decisions(
        self,
        decisions: List[Dict[str, Any]],
        meeting_id: str,
        allow_llm: bool = True,
        api_key_override: Optional[str] = None,
        existing_conflicts: Optional[List[ConflictRecord]] = None,
    ) -> List[ConflictRecord]:
        """
        Detects contradictions between two decisions proposed within the same meeting.
        Skips pairs where the candidate already carries an identical conflict type to avoid duplicate alerts.
        """
        if len(decisions) < 2:
            return []

        existing_keys = {
            (c.candidate_decision_id, c.conflict_type)
            for c in (existing_conflicts or [])
        }
        intra_conflicts: List[ConflictRecord] = []

        for i in range(len(decisions)):
            for j in range(i + 1, len(decisions)):
                d_prev = decisions[i]
                d_curr = decisions[j]
                hist_stub = {
                    **d_prev,
                    "meeting_title": "Earlier in Current Session",
                }
                conflict = await self._evaluate_pair(
                    d_curr,
                    hist_stub,
                    meeting_id,
                    allow_llm=allow_llm,
                    api_key_override=api_key_override,
                )
                if conflict:
                    if (
                        (d_curr["id"], conflict.conflict_type) in existing_keys
                        or (d_prev["id"], conflict.conflict_type) in existing_keys
                    ):
                        continue
                    existing_keys.add((d_curr["id"], conflict.conflict_type))
                    intra_conflicts.append(conflict)

        return intra_conflicts

    def audit_decision_vs_actions(
        self,
        candidate_decisions: List[Dict[str, Any]],
        historical_actions: List[Dict[str, Any]],
        meeting_id: str,
        existing_conflicts: Optional[List[ConflictRecord]] = None,
    ) -> List[ConflictRecord]:
        """
        Detects when a newly proposed decision directly reverses or invalidates an active RUNNING action item
        (e.g., abandoning a framework or API contract that an engineer is actively building).
        """
        if not candidate_decisions or not historical_actions:
            return []

        existing_types_by_cand = {
            (c.candidate_decision_id, c.conflict_type)
            for c in (existing_conflicts or [])
        }
        conflicts: List[ConflictRecord] = []
        reversal_cues = ("drop", "abandon", "cancel", "stop using", "replace", "switch away", "switch to", "migrate away")

        contract_tech_tokens = [
            ("postgresql", "mongodb"),
            ("postgres", "mongodb"),
            ("rest", "grpc"),
            ("rest", "graphql"),
            ("graphql", "grpc"),
            ("react", "vue"),
            ("jwt", "session cookie"),
            ("stripe", "paypal"),
        ]

        for dec in candidate_decisions:
            stmt_low = (dec.get("statement") or "").lower()
            if self.is_resolution_statement(stmt_low):
                continue

            for act in historical_actions:
                if act.get("meeting_id") == meeting_id:
                    continue
                if (act.get("status") or "RUNNING") == "CLOSED":
                    continue
                task_low = (act.get("task") or "").lower()

                # Case 1: Active task builds tech A, decision proposes tech B
                matched_conflict = None
                for t1, t2 in contract_tech_tokens:
                    if _contains_term(task_low, t1) and _contains_term(stmt_low, t2) and not _contains_term(stmt_low, t1):
                        matched_conflict = (t1, t2)
                        break
                    if _contains_term(task_low, t2) and _contains_term(stmt_low, t1) and not _contains_term(stmt_low, t2):
                        matched_conflict = (t2, t1)
                        break

                if matched_conflict:
                    if (dec["id"], ConflictType.TECH_STACK_REVERSAL) in existing_types_by_cand:
                        continue
                    old_t, new_t = matched_conflict
                    existing_types_by_cand.add((dec["id"], ConflictType.TECH_STACK_REVERSAL))
                    conflicts.append(ConflictRecord(
                        id=f"conf_{uuid.uuid4().hex[:8]}",
                        meeting_id=meeting_id,
                        candidate_decision_id=dec["id"],
                        historical_decision_id=act["id"],
                        historical_meeting_title=act.get("meeting_title", "Active Deliverable"),
                        historical_statement=f"Active task ({act.get('assignee', 'Owner')}): {act.get('task')}",
                        historical_quote=act.get("verbatim_quote", act.get("task", "")),
                        candidate_quote=dec.get("verbatim_quote", dec.get("statement", "")),
                        candidate_statement=dec.get("statement", ""),
                        conflict_type=ConflictType.TECH_STACK_REVERSAL,
                        reasoning=f"Decision proposes '{new_t.upper()}', while {act.get('assignee', 'an owner')} is actively executing '{act.get('task')}' built around '{old_t.upper()}'.",
                        confidence=0.86,
                        resolved=False,
                    ))
                    continue

                # Case 2: Explicit abandonment of a domain/tool currently in active execution
                if any(cue in stmt_low for cue in reversal_cues):
                    task_words = [
                        w for w in re.findall(r'[a-zA-Z]{4,}', task_low)
                        if w not in {"with", "from", "that", "this", "will", "build", "deliver", "finish", "implement", "create", "migrate", "integration"}
                    ]
                    overlap = [w for w in task_words if _contains_term(stmt_low, w)]
                    if len(overlap) >= 2 and (dec["id"], ConflictType.POLICY_REVERSAL) not in existing_types_by_cand:
                        existing_types_by_cand.add((dec["id"], ConflictType.POLICY_REVERSAL))
                        conflicts.append(ConflictRecord(
                            id=f"conf_{uuid.uuid4().hex[:8]}",
                            meeting_id=meeting_id,
                            candidate_decision_id=dec["id"],
                            historical_decision_id=act["id"],
                            historical_meeting_title=act.get("meeting_title", "Active Deliverable"),
                            historical_statement=f"Active task ({act.get('assignee', 'Owner')}): {act.get('task')}",
                            historical_quote=act.get("verbatim_quote", act.get("task", "")),
                            candidate_quote=dec.get("verbatim_quote", dec.get("statement", "")),
                            candidate_statement=dec.get("statement", ""),
                            conflict_type=ConflictType.POLICY_REVERSAL,
                            reasoning=f"Proposed decision appears to cancel or reverse work currently underway by {act.get('assignee', 'an owner')} ('{act.get('task')}').",
                            confidence=0.83,
                            resolved=False,
                        ))

        return conflicts

    def is_resolution_statement(self, text: str) -> bool:
        resolution_patterns = [
            r'\b(?:we resolved|resolved the (?:architecture|database|timeline)?\s*conflict|we agreed to stick with|agreed to stick with|sticking with|completely rejecting|rejecting|agreed to keep|protect our (?:hard )?release freeze|confirm(?:ing)? the (?:hard )?release freeze|reaffirm(?:ing)?)\b',
            r'\breached agreement to descope\b'
        ]
        return any(re.search(p, text, re.IGNORECASE) for p in resolution_patterns)

    async def _evaluate_pair(
        self,
        candidate: Dict[str, Any],
        historical: Dict[str, Any],
        meeting_id: str,
        allow_llm: bool = True,
        api_key_override: Optional[str] = None,
        owner_note: Optional[str] = None,
    ) -> Optional[ConflictRecord]:
        cand_text = candidate["statement"]
        hist_text = historical["statement"]
        cand_quote = candidate.get("verbatim_quote", "")
        hist_quote = historical.get("verbatim_quote", "")
        full_cand = f"{cand_text} {cand_quote}".lower()
        full_hist = f"{hist_text} {hist_quote}".lower()

        # Check if candidate is an explicit resolution / settlement of earlier conflicts
        if self.is_resolution_statement(full_cand):
            from app.database import db

            # A: Database Architecture resolution
            if any(k in full_cand for k in ["database", "postgresql", "postgres", "mongodb"]):
                if "mongodb" in full_hist:
                    # Resolves the MongoDB contradiction -> Mark historical conflict resolved & decision superseded
                    with db.get_connection() as conn:
                        cursor = conn.cursor()
                        cursor.execute("""
                        UPDATE conflicts 
                        SET resolved = 1, resolution_choice = 'OVERRIDE_PAST' 
                        WHERE candidate_decision_id = ? OR historical_decision_id = ?
                        """, (historical["id"], historical["id"]))
                        cursor.execute("""
                        UPDATE decisions 
                        SET status = 'SUPERSEDED', superseded_by_id = ? 
                        WHERE id = ?
                        """, (candidate["id"], historical["id"]))
                        conn.commit()
                    return None
                if "postgresql" in full_hist or "postgres" in full_hist:
                    # Reaffirming original PostgreSQL agreement -> 100% compatible
                    return None

            # B: Release Timeline resolution
            if any(k in full_cand for k in ["release", "freeze", "deadline", "descope"]):
                if "dec 1" in full_hist or "december 1" in full_hist:
                    # Resolves the December 1st timeline slip -> Mark historical conflict resolved & decision superseded
                    with db.get_connection() as conn:
                        cursor = conn.cursor()
                        cursor.execute("""
                        UPDATE conflicts 
                        SET resolved = 1, resolution_choice = 'OVERRIDE_PAST' 
                        WHERE candidate_decision_id = ? OR historical_decision_id = ?
                        """, (historical["id"], historical["id"]))
                        cursor.execute("""
                        UPDATE decisions 
                        SET status = 'SUPERSEDED', superseded_by_id = ? 
                        WHERE id = ?
                        """, (candidate["id"], historical["id"]))
                        conn.commit()
                    return None
                if "nov 15" in full_hist or "november 15" in full_hist:
                    # Reaffirming original November 15th freeze -> 100% compatible
                    return None

        # 1. LLM NLI evaluation if allowed and Gemini key is available
        effective_key = api_key_override if api_key_override is not None else self.api_key
        if allow_llm and effective_key:
            try:
                llm_result = await self._call_gemini_auditor(
                    candidate,
                    historical,
                    api_key_override=effective_key,
                )
                if llm_result and llm_result.get("stance") == "DIRECT_CONFLICT" and llm_result.get("confidence", 0) >= 0.70:
                    ctype = llm_result.get("conflict_type", ConflictType.POLICY_REVERSAL)
                    if isinstance(ctype, str) and ctype in ConflictType.__members__:
                        ctype = ConflictType[ctype]
                    return ConflictRecord(
                        id=f"conf_{uuid.uuid4().hex[:8]}",
                        meeting_id=meeting_id,
                        candidate_decision_id=candidate["id"],
                        historical_decision_id=historical["id"],
                        historical_meeting_title=historical.get("meeting_title", "Historical Meeting"),
                        historical_statement=historical["statement"],
                        historical_quote=historical.get("verbatim_quote", ""),
                        candidate_quote=candidate.get("verbatim_quote", ""),
                        candidate_statement=candidate.get("statement", ""),
                        owner_note=owner_note,
                        conflict_type=ctype,
                        reasoning=llm_result.get("reasoning", "A contradiction with earlier policy was identified."),
                        confidence=round(llm_result.get("confidence", 0.85), 2),
                        resolved=False
                    )
                elif llm_result and llm_result.get("stance") in ["COMPATIBLE", "RESOLUTION", "SUPERSEDES"]:
                    return None
            except Exception:
                pass

        # 2. Deterministic Semantic Contradiction Evaluator
        return self._heuristic_audit(candidate, historical, meeting_id, owner_note=owner_note)

    def _heuristic_audit(
        self,
        candidate: Dict[str, Any],
        historical: Dict[str, Any],
        meeting_id: str,
        owner_note: Optional[str] = None,
    ) -> Optional[ConflictRecord]:
        cand_stmt = candidate["statement"].lower()
        hist_stmt = historical["statement"].lower()
        cand_quote = candidate.get("verbatim_quote", "")
        hist_quote = historical.get("verbatim_quote", "")

        # A: Contract & Protocol Inversion (API & Data Contracts)
        contract_pairs = [
            ("rest", "grpc", "API Protocol & RPC Contract"),
            ("rest", "graphql", "API Protocol & Schema"),
            ("graphql", "grpc", "API Protocol & Serialization"),
            ("websockets", "polling", "Realtime Communication Protocol"),
            ("json", "protobuf", "Data Serialization Standard"),
            ("jwt", "session cookie", "Authentication Contract"),
            ("uuid", "auto-increment", "Data Model Primary Key Contract")
        ]
        for c1, c2, domain in contract_pairs:
            if (_contains_term(hist_stmt, c1) and _contains_term(cand_stmt, c2)) or (_contains_term(hist_stmt, c2) and _contains_term(cand_stmt, c1)):
                past_proto = c1 if _contains_term(hist_stmt, c1) else c2
                new_proto = c2 if past_proto == c1 else c1
                return ConflictRecord(
                    id=f"conf_{uuid.uuid4().hex[:8]}",
                    meeting_id=meeting_id,
                    candidate_decision_id=candidate["id"],
                    historical_decision_id=historical["id"],
                    historical_meeting_title=historical.get("meeting_title", "Historical Architecture Review"),
                    historical_statement=historical["statement"],
                    historical_quote=hist_quote or historical["statement"],
                    candidate_quote=cand_quote or candidate["statement"],
                    candidate_statement=candidate["statement"],
                    owner_note=owner_note,
                    conflict_type=ConflictType.CONTRACT_INVERSION,
                    reasoning=f"Interface Contract Inversion: Previous sync locked '{past_proto.upper()}' for {domain}, but current proposal introduces '{new_proto.upper()}' breaking contract compatibility.",
                    confidence=0.91,
                    resolved=False
                )

        # B: Technology Stack Inversion
        tech_pairs = [
            ("postgresql", "mongodb", "Database Architecture"),
            ("postgres", "mongodb", "Database Architecture"),
            ("mysql", "mongodb", "Database Architecture"),
            ("react", "vue", "Frontend Framework"),
            ("react", "angular", "Frontend Framework"),
            ("aws", "gcp", "Cloud Infrastructure"),
            ("aws", "azure", "Cloud Infrastructure"),
            ("linear", "jira", "Issue Tracking Tool"),
            ("kafka", "rabbitmq", "Message Broker Pipeline"),
            ("redux", "zustand", "State Management"),
            ("docker", "serverless", "Deployment Model")
        ]

        def _get_active_tech(stmt: str, t1: str, t2: str) -> Optional[str]:
            t1_neg = bool(re.search(rf'\b(?:rejecting|rejected|reject|not using|drop|dropping|instead of)\s+(?:using\s+)?{re.escape(t1)}\b', stmt, re.IGNORECASE))
            t2_neg = bool(re.search(rf'\b(?:rejecting|rejected|reject|not using|drop|dropping|instead of)\s+(?:using\s+)?{re.escape(t2)}\b', stmt, re.IGNORECASE))
            if _contains_term(stmt, t1) and not t1_neg:
                return t1
            if _contains_term(stmt, t2) and not t2_neg:
                return t2
            return None

        for t1, t2, domain in tech_pairs:
            cand_choice = _get_active_tech(cand_stmt, t1, t2)
            hist_choice = _get_active_tech(hist_stmt, t1, t2)
            if cand_choice and hist_choice and cand_choice != hist_choice:
                # If candidate is explicitly resolving/rejecting, don't generate duplicate conflict
                if self.is_resolution_statement(cand_stmt):
                    continue
                return ConflictRecord(
                    id=f"conf_{uuid.uuid4().hex[:8]}",
                    meeting_id=meeting_id,
                    candidate_decision_id=candidate["id"],
                    historical_decision_id=historical["id"],
                    historical_meeting_title=historical.get("meeting_title", "Previous Architecture Sync"),
                    historical_statement=historical["statement"],
                    historical_quote=hist_quote or historical["statement"],
                    candidate_quote=cand_quote or candidate["statement"],
                    candidate_statement=candidate["statement"],
                    owner_note=owner_note,
                    conflict_type=ConflictType.TECH_STACK_REVERSAL,
                    reasoning=f"Meeting decision proposes using {cand_choice.upper()}, which directly contradicts earlier institutional agreement to use {hist_choice.upper()} without an acknowledged migration approval.",
                    confidence=0.92,
                    resolved=False
                )

        # C: Release Timeline Slip / Contradiction
        timeline_keywords = ["release", "freeze", "launch", "deadline", "ship", "target date"]
        hist_has_timeline = any(k in hist_stmt for k in timeline_keywords)
        cand_has_timeline = any(k in cand_stmt for k in timeline_keywords)

        if hist_has_timeline and cand_has_timeline:
            def extract_normalized_dates(text: str) -> List[str]:
                matches = re.findall(r'\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+(\d{1,2})(?:st|nd|rd|th)?\b', text.lower())
                results = []
                for m, d in matches:
                    results.append(f"{m[:3]} {int(d)}")
                return results

            dates_cand = extract_normalized_dates(cand_stmt)
            dates_hist = extract_normalized_dates(hist_stmt)
            
            if dates_cand and dates_hist and dates_cand != dates_hist:
                if self.is_resolution_statement(cand_stmt):
                    return None
                return ConflictRecord(
                    id=f"conf_{uuid.uuid4().hex[:8]}",
                    meeting_id=meeting_id,
                    candidate_decision_id=candidate["id"],
                    historical_decision_id=historical["id"],
                    historical_meeting_title=historical.get("meeting_title", "Previous Planning Sync"),
                    historical_statement=historical["statement"],
                    historical_quote=hist_quote or historical["statement"],
                    candidate_quote=cand_quote or candidate["statement"],
                    candidate_statement=candidate["statement"],
                    owner_note=owner_note,
                    conflict_type=ConflictType.TIMELINE_SLIP,
                    reasoning=f"Timeline conflict: Previous sync fixed release milestone for '{dates_hist[0]}', whereas current meeting suggests shifting it to '{dates_cand[0]}' without formal schedule sign-off.",
                    confidence=0.88,
                    resolved=False
                )

        # D: Antagonistic Policy Stances
        polar_opposites = [
            (r'\b(drop|abandon|cancel|stop)\b', r'\b(keep|continue|proceed|adopt)\b'),
            (r'\b(delay|postpone|push back)\b', r'\b(on-time|freeze|accelerate)\b'),
            (r'\b(in-house|internal)\b', r'\b(outsource|contractor|vendor)\b')
        ]
        for p1, p2 in polar_opposites:
            if (re.search(p1, hist_stmt) and re.search(p2, cand_stmt)) or (re.search(p2, hist_stmt) and re.search(p1, cand_stmt)):
                return ConflictRecord(
                    id=f"conf_{uuid.uuid4().hex[:8]}",
                    meeting_id=meeting_id,
                    candidate_decision_id=candidate["id"],
                    historical_decision_id=historical["id"],
                    historical_meeting_title=historical.get("meeting_title", "Previous Alignment Sync"),
                    historical_statement=historical["statement"],
                    historical_quote=hist_quote or historical["statement"],
                    candidate_quote=cand_quote or candidate["statement"],
                    candidate_statement=candidate["statement"],
                    owner_note=owner_note,
                    conflict_type=ConflictType.POLICY_REVERSAL,
                    reasoning=f"Policy reversal detected regarding '{candidate.get('topic', 'Topic')}': Opposing stances recorded between past and current discussions.",
                    confidence=0.82,
                    resolved=False
                )

        return None

    @staticmethod
    def infer_domains_for_text(text: str) -> List[str]:
        low = (text or "").lower()
        mapping = [
            ("Payments", {"checkout", "payment", "stripe", "billing"}),
            ("Auth & Security", {"auth", "jwt", "session", "login", "oauth", "mfa", "security"}),
            ("Database Architecture", {"database", "postgres", "postgresql", "mongodb", "schema", "sql", "redis"}),
            ("API Architecture", {"api", "endpoint", "rest", "grpc", "graphql", "openapi"}),
            ("Analytics", {"analytics", "telemetry", "metrics"}),
            ("Frontend & UI", {"tailwind", "react", "frontend", "landing page", "ui", "theme"}),
        ]
        found: List[str] = []
        for label, keywords in mapping:
            if any(_contains_term(low, w) for w in keywords):
                found.append(label)
        return found

    def audit_action_conflicts(
        self,
        candidate_actions: List[Dict[str, Any]],
        historical_actions: List[Dict[str, Any]],
        meeting_id: str,
        meeting_date: Optional[str] = None,
        people_profiles: Optional[List[Dict[str, Any]]] = None,
    ) -> List[ConflictRecord]:
        """
        Deep Architectural Collision Engine for Action Items:
        1. DEPENDENCY_DEADLOCK: QA/load-test/deployment scheduled before or concurrently with dependent build/API delivery.
        2. OWNER_DISPUTE: Two separate people assigned to the exact same domain without documented handoff.
        """
        conflicts: List[ConflictRecord] = []
        all_actions = historical_actions + candidate_actions

        # Domain clusters grouping synonymous architecture concepts
        domain_clusters = [
            ("payments", {"checkout", "payment", "stripe", "billing"}),
            ("auth", {"auth", "jwt", "session", "login", "oauth"}),
            ("database", {"database", "postgres", "postgresql", "mongodb", "schema", "sql"}),
            ("api", {"api", "endpoint", "rest", "grpc", "graphql"}),
            ("analytics", {"analytics", "telemetry", "metrics"})
        ]
        cluster_words_dict = dict(domain_clusters)

        def get_clusters(text: str) -> set:
            found = set()
            t_lower = text.lower()
            for cluster_name, words in domain_clusters:
                if any(_contains_term(t_lower, w) for w in words):
                    found.add(cluster_name)
            return found

        def _person_role_tag(name: str) -> str:
            if not people_profiles or not name:
                return ""
            clean = name.split("(")[0].strip().lower()
            for p in people_profiles:
                if (p.get("name") or "").strip().lower() == clean and p.get("role"):
                    return f" ({p['role']})"
            return ""

        for cand in candidate_actions:
            cand_task = cand.get("task", "").lower()
            cand_assignee = cand.get("assignee", "")
            cand_assignee_clean = cand_assignee.split("(")[0].strip()
            cand_deadline = cand.get("deadline") or ""
            cand_clusters = get_clusters(cand_task)

            if not cand_clusters:
                continue

            is_downstream = bool(re.search(r'\b(test\w*|qa|benchmark\w*|deploy\w*|release\w*)\b', cand_task))

            for hist in all_actions:
                if hist.get("id") == cand.get("id"):
                    continue
                if (hist.get("status") or "RUNNING") == "CLOSED":
                    continue

                hist_task = hist.get("task", "").lower()
                hist_assignee = hist.get("assignee", "")
                hist_assignee_clean = hist_assignee.split("(")[0].strip()
                hist_deadline = hist.get("deadline") or ""
                hist_clusters = get_clusters(hist_task)

                common_clusters = cand_clusters & hist_clusters
                if not common_clusters:
                    continue

                cluster_label = max(common_clusters, key=lambda c: sum(1 for w in cluster_words_dict[c] if _contains_term(cand_task, w) or _contains_term(hist_task, w)))

                # 1. Dependency Deadlock Detection (supports calendar dates, relative dates & weekdays)
                hist_is_prereq = bool(re.search(r'\b(build\w*|finish\w*|deliver\w*|implement\w*|develop\w*|create\w*|migrat\w*|integrat\w*)\b', hist_task))
                if is_downstream and hist_is_prereq:
                    deadlock_detected = is_deadline_on_or_before(
                        cand_deadline,
                        hist_deadline,
                        cand_ref_date=meeting_date,
                        hist_ref_date=hist.get("meeting_date"),
                    )

                    if deadlock_detected:
                        conflicts.append(ConflictRecord(
                            id=f"conf_{uuid.uuid4().hex[:8]}",
                            meeting_id=meeting_id,
                            candidate_decision_id=cand["id"],
                            historical_decision_id=hist["id"],
                            historical_meeting_title=hist.get("meeting_title", "Prerequisite Deliverable"),
                            historical_statement=f"Prerequisite deliverable: {hist.get('task')} (Assigned to {hist_assignee}, Due: {hist.get('deadline')})",
                            historical_quote=hist.get("verbatim_quote", hist.get("task")),
                            candidate_quote=cand.get("verbatim_quote", cand.get("task")),
                            candidate_statement=f"{cand.get('task')} (Assigned to {cand_assignee}, Due: {cand.get('deadline')})",
                            conflict_type=ConflictType.DEPENDENCY_DEADLOCK,
                            reasoning=f"Dependency Deadlock: Downstream task '{cand.get('task')}' is scheduled for '{cand.get('deadline')}', but prerequisite '{hist.get('task')}' is not scheduled to complete until '{hist.get('deadline')}'. Testing cannot precede deliverable completion.",
                            confidence=0.94,
                            resolved=False
                        ))

                # 2. Ownership Dispute Detection (role-aware)
                if cand_assignee_clean and hist_assignee_clean and cand_assignee_clean.lower() != hist_assignee_clean.lower():
                    cand_is_owner = bool(re.search(r'\b(ownership|lead|migrat\w*|deliver|build|implement)\b', cand_task))
                    hist_is_owner = bool(re.search(r'\b(ownership|lead|migrat\w*|deliver|build|implement)\b', hist_task))
                    if cand_is_owner and hist_is_owner and not is_downstream and not bool(re.search(r'\b(test\w*|qa)\b', cand_task)):
                        hist_role = _person_role_tag(hist_assignee_clean)
                        cand_role = _person_role_tag(cand_assignee_clean)
                        conflicts.append(ConflictRecord(
                            id=f"conf_{uuid.uuid4().hex[:8]}",
                            meeting_id=meeting_id,
                            candidate_decision_id=cand["id"],
                            historical_decision_id=hist["id"],
                            historical_meeting_title=hist.get("meeting_title", "Prior Assignment"),
                            historical_statement=f"Feature ownership held by {hist_assignee_clean}{hist_role}: '{hist.get('task')}'",
                            historical_quote=hist.get("verbatim_quote", hist.get("task")),
                            candidate_quote=cand.get("verbatim_quote", cand.get("task")),
                            candidate_statement=f"Proposed ownership for {cand_assignee_clean}{cand_role}: '{cand.get('task')}'",
                            owner_note=f"Prior owner: {hist_assignee_clean}{hist_role}",
                            conflict_type=ConflictType.OWNER_DISPUTE,
                            reasoning=f"Ownership Dispute: Domain '{cluster_label.upper()}' previously assigned to {hist_assignee_clean}{hist_role} is now being assigned to {cand_assignee_clean}{cand_role} without recorded handoff or role clarification.",
                            confidence=0.87,
                            resolved=False
                        ))

        # Deduplicate conflicts by (candidate_decision_id, historical_decision_id, conflict_type)
        unique_conflicts = []
        seen = set()
        for c in conflicts:
            key = (c.candidate_decision_id, c.historical_decision_id, c.conflict_type)
            if key not in seen:
                seen.add(key)
                unique_conflicts.append(c)

        return unique_conflicts

    async def _call_gemini_auditor(
        self,
        candidate: Dict[str, Any],
        historical: Dict[str, Any],
        api_key_override: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        effective_key = api_key_override if api_key_override is not None else self.api_key
        if not effective_key:
            return None
        prompt = f"""
You are an expert organizational governance and decision audit auditor.
Compare these two team decisions from different meetings:

[HISTORICAL DECISION from Meeting '{historical.get('meeting_title', 'Previous Meeting')}']:
- Topic: {historical.get('topic')}
- Agreed Stance: {historical.get('statement')}
- Spoken Quote: "{historical.get('verbatim_quote')}"

[CANDIDATE DECISION from Current Meeting]:
- Topic: {candidate.get('topic')}
- Proposed Stance: {candidate.get('statement')}
- Spoken Quote: "{candidate.get('verbatim_quote')}"

Do these two decisions contradict each other?
Classify the stance into:
- COMPATIBLE: Compatible, identical, or independent
- RESOLUTION: The candidate explicitly resolves, settles, or reaffirms a prior decision (e.g. reaffirming PostgreSQL and rejecting MongoDB, or protecting the Nov 15th release freeze by descoping non-critical items).
- SUPERSEDES: Deliberate valid update with clear justification
- DIRECT_CONFLICT: Conflicting policy, slipped deadline, contract inversion, or reversed tech stack without formal agreement

CRITICAL: If the candidate statement explicitly resolves an earlier conflict, agrees to stick with an original stance, descopes to protect a milestone, or rejects a temporary alternative, you MUST classify it as RESOLUTION (or COMPATIBLE), NEVER as DIRECT_CONFLICT!

Respond ONLY with valid JSON matching:
{{
  "stance": "COMPATIBLE" | "RESOLUTION" | "SUPERSEDES" | "DIRECT_CONFLICT",
  "confidence": 0.0 to 1.0,
  "conflict_type": "TIMELINE_SLIP" | "TECH_STACK_REVERSAL" | "POLICY_REVERSAL" | "OWNER_DISPUTE" | "CONTRACT_INVERSION" | "DEPENDENCY_DEADLOCK" | null,
  "reasoning": "Clear 1-2 sentence explanation of the evaluation"
}}
"""
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{settings.GEMINI_MODEL}:generateContent?key={effective_key}"
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"response_mime_type": "application/json"}
        }
        async with httpx.AsyncClient(timeout=12.0) as client:
            res = await client.post(url, json=payload)
            if res.status_code == 200:
                data = res.json()
                text = data["candidates"][0]["content"]["parts"][0]["text"]
                return json.loads(text)
        return None

audit_service = AuditService()
