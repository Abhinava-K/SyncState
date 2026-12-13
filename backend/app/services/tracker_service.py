import hashlib
import random
from typing import List, Dict, Any, Optional
import httpx
from app.config import settings
from app.database import db
from app.schemas.payloads import CreatedTicket

class TrackerService:
    def __init__(self):
        pass

    @property
    def mode(self):
        return settings.INTEGRATION_MODE

    @property
    def linear_key(self):
        return settings.LINEAR_API_KEY

    @property
    def github_token(self):
        return settings.GITHUB_TOKEN

    @property
    def github_repo(self):
        return settings.GITHUB_REPO

    def _generate_mock_ticket(
        self,
        action_id: str,
        task: str,
        assignee: str,
        deadline: Optional[str],
        provider: str = "linear",
        github_repo: Optional[str] = None,
    ) -> CreatedTicket:
        # Deterministic ticket ID based on hash
        seed = int(hashlib.md5(f"{action_id}_{task}".encode('utf-8')).hexdigest(), 16)
        num = (seed % 900) + 100
        repo = github_repo or self.github_repo

        if provider == "linear":
            ticket_id = f"SYN-{num}"
            url = f"https://linear.app/syncstate/issue/{ticket_id}"
        else:
            ticket_id = f"#{num}"
            url = f"https://github.com/{repo}/issues/{num}"

        return CreatedTicket(
            action_id=action_id,
            task=task,
            assignee=assignee,
            deadline=deadline,
            ticket_id=ticket_id,
            url=url,
            provider=provider
        )

    async def dispatch_action_items(
        self,
        action_ids: List[str],
        provider: str = "linear",
        workspace_id: str = "ws_default",
        allow_live: bool = True,
    ) -> List[CreatedTicket]:
        """
        Dispatches approved action items to Linear or GitHub Issues using per-workspace credentials.
        """
        created_tickets: List[CreatedTicket] = []
        creds = db.get_workspace_credentials(workspace_id)
        eff_mode = creds.get("integration_mode") or self.mode
        eff_linear_key = creds.get("linear_api_key") or self.linear_key
        eff_github_token = creds.get("github_token") or self.github_token
        eff_github_repo = creds.get("github_repo") or self.github_repo

        all_actions = db.get_all_active_tasks(workspace_id=workspace_id)
        target_actions = [a for a in all_actions if a["id"] in action_ids]

        for action in target_actions:
            # If already has an external ticket URL, reuse it (Idempotent)
            if action.get("external_issue_url"):
                created_tickets.append(CreatedTicket(
                    action_id=action["id"],
                    task=action["task"],
                    assignee=action["assignee"],
                    deadline=action.get("deadline"),
                    ticket_id="SYNCED",
                    url=action["external_issue_url"],
                    provider=provider
                ))
                continue

            # Try live API if plan allows it, configured, and mode is 'live'
            ticket = None
            if allow_live and eff_mode == "live":
                if provider == "linear" and eff_linear_key:
                    ticket = await self._dispatch_to_linear(action, linear_key=eff_linear_key)
                elif provider == "github" and eff_github_token:
                    ticket = await self._dispatch_to_github(
                        action,
                        github_token=eff_github_token,
                        github_repo=eff_github_repo,
                    )

            # Fallback to deterministic mock ticket
            if not ticket:
                ticket = self._generate_mock_ticket(
                    action_id=action["id"],
                    task=action["task"],
                    assignee=action["assignee"],
                    deadline=action.get("deadline"),
                    provider=provider,
                    github_repo=eff_github_repo,
                )

            # Save created URL to database
            db.update_action_item(action["id"], {"external_issue_url": ticket.url})
            created_tickets.append(ticket)

        return created_tickets

    async def _dispatch_to_linear(self, action: Dict[str, Any], linear_key: Optional[str] = None) -> Optional[CreatedTicket]:
        try:
            key = linear_key or self.linear_key
            query = """
            mutation CreateIssue($title: String!, $description: String!, $teamId: String!) {
                issueCreate(input: {title: $title, description: $description, teamId: $teamId}) {
                    success
                    issue { id identifier url }
                }
            }
            """
            desc = f"**Assignee**: {action['assignee']}\n**Deadline**: {action.get('deadline', 'N/A')}\n\n*Created via SyncState Meeting Agent*\n> \"{action.get('verbatim_quote', '')}\""
            headers = {"Authorization": key, "Content-Type": "application/json"}
            payload = {
                "query": query,
                "variables": {
                    "title": action["task"],
                    "description": desc,
                    "teamId": settings.LINEAR_TEAM_ID or "default"
                }
            }
            async with httpx.AsyncClient(timeout=10.0) as client:
                res = await client.post("https://api.linear.app/graphql", json=payload, headers=headers)
                if res.status_code == 200:
                    data = res.json()
                    issue = data.get("data", {}).get("issueCreate", {}).get("issue")
                    if issue:
                        return CreatedTicket(
                            action_id=action["id"],
                            task=action["task"],
                            assignee=action["assignee"],
                            deadline=action.get("deadline"),
                            ticket_id=issue["identifier"],
                            url=issue["url"],
                            provider="linear"
                        )
        except Exception:
            pass
        return None

    async def _dispatch_to_github(
        self,
        action: Dict[str, Any],
        github_token: Optional[str] = None,
        github_repo: Optional[str] = None,
    ) -> Optional[CreatedTicket]:
        try:
            token = github_token or self.github_token
            repo = github_repo or self.github_repo
            url = f"https://api.github.com/repos/{repo}/issues"
            headers = {
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json"
            }
            desc = f"**Assignee**: {action['assignee']}\n**Deadline**: {action.get('deadline', 'N/A')}\n\n*Created via SyncState Meeting Agent*\n> \"{action.get('verbatim_quote', '')}\""
            payload = {
                "title": action["task"],
                "body": desc,
                "labels": ["syncstate", "action-item"]
            }
            async with httpx.AsyncClient(timeout=10.0) as client:
                res = await client.post(url, json=payload, headers=headers)
                if res.status_code == 201:
                    data = res.json()
                    return CreatedTicket(
                        action_id=action["id"],
                        task=action["task"],
                        assignee=action["assignee"],
                        deadline=action.get("deadline"),
                        ticket_id=f"#{data['number']}",
                        url=data["html_url"],
                        provider="github"
                    )
        except Exception:
            pass
        return None

tracker_service = TrackerService()

