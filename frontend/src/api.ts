import {
  MeetingIngestResponse,
  WeeklyDigestResponse,
  MeetingSummaryItem,
  AuthResponse,
  WorkspaceInfo,
  ActionLineageResponse,
  MeetingSpeakersResponse,
  EnrolledSpeakerProfile,
  AudioAnalyzeResponse,
  IngestJobStatus,
  PlanTier,
  SettingsResponse,
  WorkspacePlanInfo,
  PersonProfile,
  ExtractedDecision,
  ConflictRecord,
} from './types';
import { BrowserCluster, BrowserSegment } from './utils/audioWav';

const API_BASE = (import.meta.env.VITE_API_URL as string)?.replace(/\/$/, '') || '/api';

export function getActiveWorkspaceId(): string {
  return localStorage.getItem('syncstate_workspace_id') || 'ws_default';
}

export function setActiveWorkspaceId(workspaceId: string): void {
  localStorage.setItem('syncstate_workspace_id', workspaceId);
}

export function getAuthToken(): string | null {
  return localStorage.getItem('syncstate_token');
}

export function setAuthToken(token: string | null): void {
  if (token) {
    localStorage.setItem('syncstate_token', token);
  } else {
    localStorage.removeItem('syncstate_token');
  }
}

export function getStoredUserId(): string | null {
  const userStr = localStorage.getItem('syncstate_user');
  if (!userStr) return null;
  try {
    const user = JSON.parse(userStr);
    return user.id || null;
  } catch {
    return null;
  }
}

export async function fetchJson<T>(url: string, options?: RequestInit): Promise<T> {
  const wsId = getActiveWorkspaceId();
  const userId = getStoredUserId();
  const token = getAuthToken();
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    'X-Workspace-Id': wsId,
    ...(options?.headers as Record<string, string> || {}),
  };
  if (token) {
    headers['Authorization'] = `Bearer ${token}`;
  }
  if (userId) {
    headers['X-User-Id'] = userId;
  }

  const res = await fetch(`${API_BASE}${url}`, {
    ...options,
    headers,
  });

  if (!res.ok) {
    const errorData = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(errorData.detail || `Request failed with status ${res.status}`);
  }

  return res.json();
}

async function postFormData<T>(url: string, formData: FormData): Promise<T> {
  const wsId = getActiveWorkspaceId();
  const token = getAuthToken();
  const headers: Record<string, string> = {
    'X-Workspace-Id': wsId,
  };
  if (token) {
    headers['Authorization'] = `Bearer ${token}`;
  }
  const res = await fetch(`${API_BASE}${url}`, {
    method: 'POST',
    headers,
    body: formData,
  });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(errorData.detail || `Request failed with status ${res.status}`);
  }
  return res.json();
}

export const api = {
  // Auth & Multi-Tenancy
  login: (payload: { email: string; password: string }) =>
    fetchJson<AuthResponse>('/auth/login', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  register: (payload: { email: string; name: string; password: string; organization_name?: string }) =>
    fetchJson<AuthResponse>('/auth/register', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  getMe: () => fetchJson<AuthResponse>('/auth/me'),

  deleteAccount: () => fetchJson<{ status: string; message: string }>('/auth/me', { method: 'DELETE' }),

  forgotPassword: (email: string) =>
    fetchJson<{ status: string; message: string }>('/auth/forgot-password', {
      method: 'POST',
      body: JSON.stringify({ email }),
    }),

  submitContact: (payload: {
    inquiry_type: 'general' | 'security' | 'privacy' | 'enterprise';
    name: string;
    email: string;
    message: string;
    consent_accepted: boolean;
  }) =>
    fetchJson<{ status: string; reference_id: string; message: string }>('/contact', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  createWorkspace: (name: string) =>
    fetchJson<WorkspaceInfo>(`/auth/workspaces?name=${encodeURIComponent(name)}`, {
      method: 'POST',
    }),

  getWorkspacePlan: () => fetchJson<WorkspacePlanInfo>('/auth/plan'),

  downgradeToFreePlan: () =>
    fetchJson<WorkspacePlanInfo>('/auth/plan', {
      method: 'POST',
      body: JSON.stringify({ plan_tier: 'free' }),
    }),

  createBillingCheckout: (plan_tier: 'pro' | 'max') =>
    fetchJson<{ checkout_url: string; session_id: string }>('/billing/checkout', {
      method: 'POST',
      body: JSON.stringify({ plan_tier }),
    }),

  verifyBillingCheckout: (session_id: string) =>
    fetchJson<WorkspacePlanInfo>('/billing/checkout/verify', {
      method: 'POST',
      body: JSON.stringify({ session_id }),
    }),

  // Reset database to clean slate
  resetData: () => fetchJson<{ status: string; message: string }>('/reset', { method: 'POST' }),

  // Seed demo meetings
  seedDemo: () => fetchJson<{ status: string; message: string; seeded_meeting_id: string }>('/seed', { method: 'POST' }),

  // Meetings
  listMeetings: () => fetchJson<MeetingSummaryItem[]>('/meetings'),
  getMeeting: (meetingId: string) => fetchJson<MeetingIngestResponse>(`/meetings/${meetingId}`),
  deleteMeeting: (meetingId: string) =>
    fetchJson<{ status: string; message: string }>(`/meetings/${meetingId}`, {
      method: 'DELETE',
    }),
  ingestMeeting: (payload: {
    meeting_title: string;
    date: string;
    turns?: any[];
    raw_text?: string;
    speaker_clusters?: Record<string, BrowserCluster>;
  }) =>
    fetchJson<MeetingIngestResponse>('/meetings/ingest', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  uploadMeeting: (formData: FormData) =>
    postFormData<MeetingIngestResponse>('/meetings/upload', formData),
  uploadMeetingAsync: (formData: FormData) =>
    postFormData<IngestJobStatus>('/meetings/upload-async', formData),
  getIngestJob: (jobId: string) =>
    fetchJson<IngestJobStatus>(`/meetings/jobs/${jobId}`),
  getMeetingCapabilities: () =>
    fetchJson<{
      gemini_audio_enabled: boolean;
      gemini_llm_enabled?: boolean;
      max_upload_mb: number;
      chunk_window_sec: number;
      plan_tier?: PlanTier;
      max_single_audio_seconds?: number;
      max_audio_minutes_per_month?: number;
      audio_minutes_used_this_month?: number;
      max_voiceprint_profiles?: number;
    }>('/meetings/capabilities'),
  transcribeAudioChunk: (formData: FormData) =>
    postFormData<{ turns: any[]; offset_sec: number }>('/meetings/transcribe-chunk', formData),
  uploadMeetingAndPoll: async (
    formData: FormData,
    onProgress?: (pct: number, stage: string) => void,
    signal?: AbortSignal
  ): Promise<MeetingIngestResponse> => {
    const queued = await postFormData<IngestJobStatus>('/meetings/upload-async', formData);
    onProgress?.(queued.progress_pct, queued.stage);
    const maxPolls = 180; // ~2 min max polling window
    for (let i = 0; i < maxPolls; i++) {
      if (signal?.aborted) {
        throw new Error('Upload cancelled.');
      }
      await new Promise((r) => setTimeout(r, 650));
      if (signal?.aborted) {
        throw new Error('Upload cancelled.');
      }
      const status = await fetchJson<IngestJobStatus>(`/meetings/jobs/${queued.job_id}`);
      onProgress?.(status.progress_pct, status.stage);
      if (status.status === 'completed' && status.result) {
        return status.result;
      }
      if (status.status === 'failed') {
        throw new Error(status.error || 'Background ingest job failed.');
      }
    }
    throw new Error('Ingest job timed out waiting for completion.');
  },
  analyzeAudioFile: (formData: FormData) =>
    postFormData<AudioAnalyzeResponse>('/meetings/speakers/analyze', formData),
  matchClientVoiceprints: (payload: {
    segments: BrowserSegment[];
    clusters: Record<string, BrowserCluster>;
  }) =>
    fetchJson<AudioAnalyzeResponse>('/meetings/speakers/match', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  getBiometricPolicy: () =>
    fetchJson<{ workspace_id: string; voiceprints_enabled: boolean }>('/meetings/speakers/policy'),
  updateBiometricPolicy: (payload: { voiceprints_enabled: boolean; purge_existing?: boolean }) =>
    fetchJson<{ status: string; workspace_id: string; voiceprints_enabled: boolean; purged_existing: boolean }>(
      '/meetings/speakers/policy',
      {
        method: 'PATCH',
        body: JSON.stringify(payload),
      }
    ),
  getDecisionLedger: () => fetchJson<any[]>('/meetings/memory/ledger'),

  // Speaker Diarization & Voiceprint Profiles
  getMeetingSpeakers: (meetingId: string) =>
    fetchJson<MeetingSpeakersResponse>(`/meetings/${meetingId}/speakers`),
  renameMeetingSpeaker: (
    meetingId: string,
    payload: {
      old_speaker: string;
      new_speaker: string;
      save_voiceprint: boolean;
      consent_accepted: boolean;
    }
  ) =>
    fetchJson<{ status: string; enrolled_voiceprint: boolean; meeting: MeetingIngestResponse }>(
      `/meetings/${meetingId}/speakers/rename`,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      }
    ),
  listSpeakerProfiles: () => fetchJson<EnrolledSpeakerProfile[]>('/meetings/speakers/profiles'),
  deleteSpeakerProfile: (profileId: string) =>
    fetchJson<{ status: string; message: string }>(`/meetings/speakers/profiles/${profileId}`, {
      method: 'DELETE',
    }),

  // Settings
  getSettings: () => fetchJson<SettingsResponse>('/settings'),
  updateSettings: (payload: {
    github_token?: string;
    github_repo?: string;
    linear_api_key?: string;
    integration_mode?: 'mock' | 'live';
    digest_webhook_url?: string;
  }) =>
    fetchJson<SettingsResponse & { status: string; message: string }>('/settings', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  // Staging & Governance
  resolveConflict: (conflictId: string, choice: 'OVERRIDE_PAST' | 'EDIT_NEW' | 'DISMISS', editedStatement?: string) =>
    fetchJson<{ status: string; message: string; new_conflicts_count?: number }>(`/staging/conflicts/${conflictId}/resolve`, {
      method: 'POST',
      body: JSON.stringify({ resolution_choice: choice, edited_statement: editedStatement }),
    }),

  resolveOpenDecision: (
    openDecisionId: string,
    payload: { action: 'RESOLVE' | 'DEFER'; decision_statement?: string; decider?: string; topic?: string }
  ) =>
    fetchJson<{
      status: string;
      open_decision_id: string;
      resolution: 'RESOLVED' | 'DEFERRED';
      decision?: ExtractedDecision;
      conflicts: ConflictRecord[];
    }>(`/staging/open-decisions/${openDecisionId}/resolve`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),

  // People & Roles
  listPeople: () => fetchJson<PersonProfile[]>('/people'),
  upsertPerson: (payload: {
    name: string;
    role?: string;
    authority_level?: 'lead' | 'owner' | 'member';
    owned_domains?: string[];
  }) =>
    fetchJson<PersonProfile>('/people', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  updatePerson: (
    personId: string,
    payload: {
      role?: string;
      authority_level?: 'lead' | 'owner' | 'member';
      owned_domains?: string[];
    }
  ) =>
    fetchJson<PersonProfile>(`/people/${personId}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  updateActionItem: (actionId: string, updates: any) =>
    fetchJson<{ status: string }>(`/staging/actions/${actionId}`, {
      method: 'PATCH',
      body: JSON.stringify(updates),
    }),

  commitStaging: (meetingId: string, approvedActionIds: string[], approvedDecisionIds: string[], trackerTarget: 'linear' | 'github') =>
    fetchJson<{ success: boolean; created_tickets: any[]; message: string }>(`/staging/meetings/${meetingId}/commit`, {
      method: 'POST',
      body: JSON.stringify({
        approved_action_ids: approvedActionIds,
        approved_decision_ids: approvedDecisionIds,
        tracker_target: trackerTarget,
      }),
    }),

  // Digests
  getWeeklyDigest: () => fetchJson<WeeklyDigestResponse>('/digests/weekly'),
  dispatchWeeklyDigest: (webhookUrl?: string) =>
    fetchJson<{
      status: string;
      workspace_id: string;
      members_count: number;
      urgent_deadlines_count: number;
      http_status: number;
    }>('/digests/weekly/dispatch', {
      method: 'POST',
      body: JSON.stringify(webhookUrl ? { webhook_url: webhookUrl } : {}),
    }),

  // Action Lineage & Lifecycle Ledger
  getActionLineage: () => fetchJson<ActionLineageResponse>('/actions/lineage'),
  updateActionStatus: (actionId: string, status: 'RUNNING' | 'CLOSED' | 'BLOCKED', meetingId?: string, note?: string) =>
    fetchJson<{ status: string }>(`/actions/${actionId}/status`, {
      method: 'POST',
      body: JSON.stringify({ status, meeting_id: meetingId, note }),
    }),
  seedActionLineageDemo: () =>
    fetchJson<{ status: string; message: string; action_completed: string; action_followup: string; meetings: string[] }>(
      '/actions/seed-lineage-journey',
      { method: 'POST' }
    ),
};
