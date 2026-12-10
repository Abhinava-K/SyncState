export interface DiarizedTurn {
  turn_index: number;
  speaker: string;
  timestamp: string;
  text: string;
}

export interface ExtractedDecision {
  id: string;
  meeting_id?: string;
  topic: string;
  statement: string;
  speaker: string;
  turn_index: number;
  verbatim_quote: string;
  status: 'ACTIVE' | 'SUPERSEDED' | 'CONFLICTED' | 'DROPPED';
  superseded_by_id?: string;
}

export interface ActionHistoryEvent {
  id: string;
  action_id: string;
  meeting_id: string;
  meeting_title: string;
  meeting_date?: string;
  event_type: 'CREATED' | 'MODIFIED' | 'COMPLETED' | 'HANDED_OFF' | 'BLOCKED' | 'REOPENED';
  assignee: string;
  previous_assignee?: string;
  change_summary: string;
  verbatim_quote?: string;
  speaker?: string;
  created_at?: string;
}

export interface ExtractedActionItem {
  id: string;
  workspace_id?: string;
  meeting_id?: string;
  task: string;
  assignee: string;
  deadline?: string;
  priority: 'low' | 'medium' | 'high' | 'urgent';
  turn_index: number;
  verbatim_quote: string;
  is_approved: boolean;
  status: 'RUNNING' | 'CLOSED' | 'BLOCKED';
  parent_action_id?: string;
  origin_meeting_title?: string;
  origin_meeting_date?: string;
  closed_in_meeting_id?: string;
  external_issue_url?: string;
  created_at?: string;
  history?: ActionHistoryEvent[];
}

export interface ActionLineageResponse {
  actions: ExtractedActionItem[];
  total_actions: number;
  running_count: number;
  closed_count: number;
  blocked_count: number;
}

export interface ConflictRecord {
  id: string;
  meeting_id?: string;
  candidate_decision_id: string;
  historical_decision_id: string;
  historical_meeting_title: string;
  historical_statement: string;
  historical_quote: string;
  candidate_quote: string;
  conflict_type: 'TIMELINE_SLIP' | 'TECH_STACK_REVERSAL' | 'POLICY_REVERSAL' | 'OWNER_DISPUTE' | 'DEPENDENCY_DEADLOCK' | 'CONTRACT_INVERSION';
  reasoning: string;
  confidence: number;
  resolved: boolean;
  resolution_choice?: 'OVERRIDE_PAST' | 'EDIT_NEW' | 'DISMISS';
}

export interface ActionLifecycleUpdate {
  id: string;
  action_id?: string;
  task: string;
  update_type: 'COMPLETED' | 'MODIFIED' | 'HANDED_OFF' | 'PROGRESS';
  speaker: string;
  assignee: string;
  previous_assignee?: string;
  details: string;
  turn_index: number;
  verbatim_quote: string;
}

export interface MeetingIngestResponse {
  meeting_id: string;
  meeting_title: string;
  date: string;
  turns: DiarizedTurn[];
  decisions: ExtractedDecision[];
  action_items: ExtractedActionItem[];
  action_updates?: ActionLifecycleUpdate[];
  conflicts: ConflictRecord[];
  has_conflicts: boolean;
  unresolved_conflict_count: number;
}

export interface CreatedTicket {
  action_id: string;
  task: string;
  assignee: string;
  deadline?: string;
  ticket_id: string;
  url: string;
  provider: string;
}

export interface TaskReminder {
  action_id: string;
  task: string;
  assignee: string;
  deadline: string;
  hours_remaining?: number;
  urgency: 'critical_24h' | 'upcoming_48h' | 'normal';
}

export interface PersonDigest {
  assignee: string;
  active_tasks: ExtractedActionItem[];
  reminders: TaskReminder[];
  decisions_count: number;
}

export interface WeeklyDigestResponse {
  generated_at: string;
  members: PersonDigest[];
  markdown_summary: string;
}

export interface MeetingSummaryItem {
  id: string;
  title: string;
  date: string;
  status: string;
  created_at: string;
}

export interface SettingsResponse {
  gemini_api_key_configured: boolean;
  gemini_model: string;
  github_configured: boolean;
  github_repo: string;
  linear_configured: boolean;
  integration_mode: string;
}

export interface UserInfo {
  id: string;
  email: string;
  name: string;
  avatar_url?: string;
}

export interface WorkspaceInfo {
  id: string;
  name: string;
  slug: string;
  role: string;
}

export interface AuthResponse {
  access_token: string;
  token_type: string;
  user: UserInfo;
  active_workspace: WorkspaceInfo;
  workspaces: WorkspaceInfo[];
}

export interface MeetingSpeakerInfo {
  speaker_label: string;
  turn_count: number;
  has_voiceprint_cluster: boolean;
  enrolled: boolean;
  matched_profile_name?: string | null;
  confidence: number;
  duration_sec: number;
}

export interface EnrolledSpeakerProfile {
  id: string;
  name: string;
  sample_count: number;
  total_duration_sec: number;
  updated_at?: string;
}

export interface MeetingSpeakersResponse {
  meeting_id: string;
  speakers: MeetingSpeakerInfo[];
  enrolled_profiles: EnrolledSpeakerProfile[];
}

export interface AudioAnalyzeSegment {
  start_sec: number;
  end_sec: number;
  speaker: string;
  confidence: number;
  matched_profile?: string | null;
}

export interface AudioAnalyzeSpeakerSummary {
  speaker_label: string;
  sample_count: number;
  total_duration_sec: number;
  matched_profile_name?: string | null;
  confidence: number;
}

export interface AudioAnalyzeResponse {
  segments: AudioAnalyzeSegment[];
  speakers: AudioAnalyzeSpeakerSummary[];
  enrolled_profiles_count: number;
  voiceprints_enabled?: boolean;
}

export interface IngestJobStatus {
  job_id: string;
  workspace_id: string;
  status: 'queued' | 'processing' | 'completed' | 'failed';
  progress_pct: number;
  stage: string;
  meeting_id?: string | null;
  error?: string | null;
  result?: MeetingIngestResponse | null;
}

