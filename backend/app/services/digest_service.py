from datetime import datetime, timedelta
import re
from typing import List, Dict, Any, Optional, Tuple
import httpx
from app.database import db
from app.schemas.payloads import TaskReminder, PersonDigest, WeeklyDigestResponse, ExtractedActionItem
from app.services.audit_service import parse_deadline_comparable

class DigestService:
    def _evaluate_deadline_urgency(
        self,
        deadline_str: Optional[str],
        now: Optional[datetime] = None,
    ) -> Tuple[str, Optional[float]]:
        """
        Evaluates urgency ('critical_24h', 'upcoming_48h', 'normal') and estimated hours remaining
        from calendar dates, relative terms, and weekdays.
        """
        if not deadline_str:
            return "normal", None
        d_lower = deadline_str.strip().lower()
        if not d_lower:
            return "normal", None

        ref_now = now or datetime.now()
        if any(k in d_lower for k in ("today", "eod", "tonight", "24h")):
            return "critical_24h", 12.0
        if "tomorrow" in d_lower:
            return "critical_24h", 24.0
        if "48h" in d_lower or "2 days" in d_lower:
            return "upcoming_48h", 48.0

        parsed = parse_deadline_comparable(deadline_str, ref_now.strftime("%Y-%m-%d"))
        if not parsed:
            return "normal", None

        kind, val = parsed
        if kind == "date":
            # Compare against end of target day (18:00 local)
            target_dt = val.replace(hour=18, minute=0, second=0, microsecond=0)
            hours_left = round((target_dt - ref_now).total_seconds() / 3600.0, 1)
            if hours_left <= 24.0:
                return "critical_24h", max(0.0, hours_left)
            if hours_left <= 48.0:
                return "upcoming_48h", hours_left
            return "normal", hours_left

        if kind == "weekday":
            today_iso = ref_now.isoweekday()
            if val > 7:
                # "next <weekday>"
                days_ahead = (val - 7 - today_iso) % 7 + 7
            else:
                days_ahead = (val - today_iso) % 7
            target_dt = (ref_now + timedelta(days=days_ahead)).replace(hour=18, minute=0, second=0, microsecond=0)
            hours_left = round((target_dt - ref_now).total_seconds() / 3600.0, 1)
            if hours_left <= 24.0:
                return "critical_24h", max(0.0, hours_left)
            if hours_left <= 48.0:
                return "upcoming_48h", hours_left
            return "normal", hours_left

        return "normal", None

    def generate_weekly_digest(self, workspace_id: str = "ws_default") -> WeeklyDigestResponse:
        all_actions = db.get_all_active_tasks(workspace_id=workspace_id)
        all_decisions = db.get_all_active_decisions(workspace_id=workspace_id)
        now = datetime.now()
        
        # Group tasks by assignee
        assignee_map: Dict[str, List[Dict[str, Any]]] = {}
        for action in all_actions:
            owner = action["assignee"].strip()
            if owner not in assignee_map:
                assignee_map[owner] = []
            assignee_map[owner].append(action)

        members: List[PersonDigest] = []
        md_lines = [
            "# SyncState Weekly Team Execution Digest",
            f"*Generated on {now.strftime('%Y-%m-%d %H:%M')}*",
            "",
            "---"
        ]

        for assignee, tasks in assignee_map.items():
            reminders: List[TaskReminder] = []
            active_items: List[ExtractedActionItem] = []

            for t in tasks:
                item = ExtractedActionItem(
                    id=t["id"],
                    workspace_id=t.get("workspace_id", workspace_id),
                    meeting_id=t.get("meeting_id"),
                    task=t["task"],
                    assignee=t["assignee"],
                    deadline=t.get("deadline"),
                    priority=t.get("priority", "medium"),
                    turn_index=t.get("turn_index", 0),
                    verbatim_quote=t.get("verbatim_quote", ""),
                    is_approved=bool(t.get("is_approved", True)),
                    status=t.get("status") or "RUNNING",
                    origin_meeting_title=t.get("meeting_title"),
                    external_issue_url=t.get("external_issue_url")
                )
                active_items.append(item)

                urgency, hours_left = self._evaluate_deadline_urgency(t.get("deadline", ""), now=now)
                reminders.append(TaskReminder(
                    action_id=t["id"],
                    task=t["task"],
                    assignee=assignee,
                    deadline=t.get("deadline") or "TBD",
                    hours_remaining=hours_left,
                    urgency=urgency # type: ignore
                ))

            # Count decisions made/spoken by this assignee
            dec_count = sum(1 for d in all_decisions if assignee.lower() in d.get("speaker", "").lower())

            members.append(PersonDigest(
                assignee=assignee,
                active_tasks=active_items,
                reminders=reminders,
                decisions_count=dec_count
            ))

            # Build markdown block for this member
            md_lines.append(f"\n### {assignee}")
            md_lines.append(f"- **Active Commitments**: {len(active_items)} tasks")
            md_lines.append(f"- **Decisions Authored/Led**: {dec_count} institutional decisions")
            
            urgent_tasks = [r for r in reminders if r.urgency in ["critical_24h", "upcoming_48h"]]
            if urgent_tasks:
                md_lines.append("- **Upcoming Deadlines (Next 48h)**:")
                for u in urgent_tasks:
                    badge = "[DUE <24h]" if u.urgency == "critical_24h" else "[DUE <48h]"
                    md_lines.append(f"  * {badge}: `{u.task}` (Deadline: {u.deadline})")

            md_lines.append("- **Task Breakdown**:")
            for item in active_items:
                link = f"([View Ticket]({item.external_issue_url}))" if item.external_issue_url else "(Pending Dispatch)"
                status_icon = "[Verified]" if item.is_approved else "[Staged]"
                md_lines.append(f"  * {status_icon} **{item.task}** — *{item.deadline}* {link}")

        md_lines.append("\n---\n*SyncState Meeting-to-Execution Engine*")

        return WeeklyDigestResponse(
            generated_at=now.isoformat(),
            members=members,
            markdown_summary="\n".join(md_lines)
        )

    async def dispatch_digest_webhook(
        self,
        workspace_id: str = "ws_default",
        webhook_url: Optional[str] = None,
    ) -> Dict[str, Any]:
        creds = db.get_workspace_credentials(workspace_id)
        target_url = (webhook_url or creds.get("digest_webhook_url") or "").strip()
        if not target_url:
            raise ValueError("No digest webhook URL configured for this workspace.")
        if not (target_url.startswith("https://") or target_url.startswith("http://")):
            raise ValueError("Digest webhook URL must start with http:// or https://.")

        digest = self.generate_weekly_digest(workspace_id=workspace_id)
        urgent_count = sum(
            1
            for m in digest.members
            for r in m.reminders
            if r.urgency in ("critical_24h", "upcoming_48h")
        )
        payload = {
            "text": f"SyncState Weekly Execution Digest ({len(digest.members)} members, {urgent_count} urgent deadline(s))\n\n{digest.markdown_summary}",
            "content": f"**SyncState Weekly Execution Digest** ({len(digest.members)} members, {urgent_count} urgent)\n{digest.markdown_summary[:1800]}",
            "workspace_id": workspace_id,
            "generated_at": digest.generated_at,
            "members_count": len(digest.members),
            "urgent_deadlines_count": urgent_count,
        }
        async with httpx.AsyncClient(timeout=10.0) as client:
            res = await client.post(target_url, json=payload)
        if res.status_code >= 400:
            raise RuntimeError(f"Webhook returned HTTP {res.status_code}: {res.text[:200]}")

        return {
            "status": "dispatched",
            "workspace_id": workspace_id,
            "members_count": len(digest.members),
            "urgent_deadlines_count": urgent_count,
            "http_status": res.status_code,
        }

digest_service = DigestService()

