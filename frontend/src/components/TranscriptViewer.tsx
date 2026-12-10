import React, { useEffect, useState } from 'react';
import { DiarizedTurn, MeetingIngestResponse, MeetingSpeakerInfo, EnrolledSpeakerProfile } from '../types';
import { api } from '../api';
import { Edit2, Check, X, Trash2, Mic, Shield } from 'lucide-react';

interface Props {
  meetingId?: string | null;
  turns: DiarizedTurn[];
  activeTurnIndex: number | null;
  onSelectTurn: (index: number) => void;
  onSpeakerRenamed?: (updatedMeeting: MeetingIngestResponse, enrolledVoiceprint: boolean) => void;
  isLoading?: boolean;
}

function parseSpeaker(speakerStr: string): { name: string; role?: string; monogram: string } {
  if (!speakerStr) return { name: 'Unknown', monogram: 'UN' };
  const match = speakerStr.match(/^(.*?)\s*\((.*?)\)$/);
  let name = speakerStr;
  let role: string | undefined = undefined;
  if (match) {
    name = match[1].trim();
    role = match[2].trim();
  }
  const cleanName = name.replace(/[^a-zA-Z0-9\s]/g, '').trim();
  const parts = cleanName.split(/\s+/).filter(Boolean);
  let monogram = 'SP';
  if (parts.length >= 2) {
    monogram = (parts[0][0] + parts[1][0]).toUpperCase();
  } else if (parts.length === 1 && parts[0].length >= 2) {
    monogram = parts[0].substring(0, 2).toUpperCase();
  } else if (parts.length === 1) {
    monogram = parts[0][0].toUpperCase();
  }
  return { name, role, monogram };
}

function deriveSpeakersFromTurns(turns: DiarizedTurn[]): MeetingSpeakerInfo[] {
  const map = new Map<string, MeetingSpeakerInfo>();
  for (const t of turns) {
    const raw = (t.speaker || '').trim();
    if (!raw) continue;
    const base = raw.split('(')[0].trim();
    if (!base) continue;
    const existing = map.get(base);
    if (existing) {
      existing.turn_count += 1;
    } else {
      map.set(base, {
        speaker_label: base,
        turn_count: 1,
        has_voiceprint_cluster: false,
        enrolled: false,
        matched_profile_name: null,
        confidence: 0,
        duration_sec: 0,
      });
    }
  }
  return Array.from(map.values());
}

export const TranscriptViewer: React.FC<Props> = ({
  meetingId,
  turns,
  activeTurnIndex,
  onSelectTurn,
  onSpeakerRenamed,
  isLoading,
}) => {
  const [speakers, setSpeakers] = useState<MeetingSpeakerInfo[]>([]);
  const [enrolledProfiles, setEnrolledProfiles] = useState<EnrolledSpeakerProfile[]>([]);
  const [editingSpeaker, setEditingSpeaker] = useState<MeetingSpeakerInfo | null>(null);
  const [newName, setNewName] = useState('');
  const [saveVoiceprint, setSaveVoiceprint] = useState(true);
  const [consentAccepted, setConsentAccepted] = useState(false);
  const [isRenaming, setIsRenaming] = useState(false);
  const [renameError, setRenameError] = useState<string | null>(null);
  const [showProfiles, setShowProfiles] = useState(false);
  const [voiceprintsEnabled, setVoiceprintsEnabled] = useState(true);

  const loadSpeakers = async (id: string, currentTurns: DiarizedTurn[]) => {
    try {
      const [res, policy] = await Promise.all([
        api.getMeetingSpeakers(id),
        api.getBiometricPolicy().catch(() => ({ voiceprints_enabled: true })),
      ]);
      setSpeakers(res.speakers.length > 0 ? res.speakers : deriveSpeakersFromTurns(currentTurns));
      setEnrolledProfiles(res.enrolled_profiles);
      setVoiceprintsEnabled(policy.voiceprints_enabled);
    } catch {
      setSpeakers(deriveSpeakersFromTurns(currentTurns));
    }
  };

  const handleToggleBiometricPolicy = async () => {
    const next = !voiceprintsEnabled;
    try {
      await api.updateBiometricPolicy({
        voiceprints_enabled: next,
        purge_existing: !next,
      });
      setVoiceprintsEnabled(next);
      if (!next) {
        setEnrolledProfiles([]);
      }
      if (meetingId) await loadSpeakers(meetingId, turns);
    } catch {
      // ignore
    }
  };

  const speakerSignature = turns.map((t) => t.speaker).join('|');

  useEffect(() => {
    setEditingSpeaker(null);
    setRenameError(null);
    if (meetingId) {
      loadSpeakers(meetingId, turns);
    } else {
      setSpeakers(deriveSpeakersFromTurns(turns));
      setEnrolledProfiles([]);
      setShowProfiles(false);
    }
  }, [meetingId, speakerSignature]);

  useEffect(() => {
    if (activeTurnIndex !== null && activeTurnIndex !== undefined) {
      const el = document.getElementById(`turn-${activeTurnIndex}`);
      if (el) {
        el.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
      }
    }
  }, [activeTurnIndex]);

  const startEditing = (spk: MeetingSpeakerInfo) => {
    setEditingSpeaker(spk);
    setNewName(spk.speaker_label.startsWith('Speaker ') ? '' : spk.speaker_label);
    setSaveVoiceprint(spk.has_voiceprint_cluster && voiceprintsEnabled);
    setConsentAccepted(false);
    setRenameError(null);
  };

  const handleRenameSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!meetingId || !editingSpeaker) return;
    const trimmed = newName.trim();
    if (!trimmed) {
      setRenameError('Enter a speaker name.');
      return;
    }
    const wantsEnroll = editingSpeaker.has_voiceprint_cluster && voiceprintsEnabled && saveVoiceprint;
    if (wantsEnroll && !consentAccepted) {
      setRenameError('Confirm biometric voiceprint consent to save this voice for future meetings.');
      return;
    }
    setIsRenaming(true);
    setRenameError(null);
    try {
      const res = await api.renameMeetingSpeaker(meetingId, {
        old_speaker: editingSpeaker.speaker_label,
        new_speaker: trimmed,
        save_voiceprint: wantsEnroll,
        consent_accepted: wantsEnroll ? consentAccepted : false,
      });
      setEditingSpeaker(null);
      await loadSpeakers(meetingId, res.meeting.turns);
      if (onSpeakerRenamed) {
        onSpeakerRenamed(res.meeting, res.enrolled_voiceprint);
      }
    } catch (err: any) {
      setRenameError(err?.message || 'Failed to rename speaker.');
    } finally {
      setIsRenaming(false);
    }
  };

  const handleDeleteProfile = async (profileId: string) => {
    try {
      await api.deleteSpeakerProfile(profileId);
      setEnrolledProfiles((prev) => prev.filter((p) => p.id !== profileId));
      if (meetingId) await loadSpeakers(meetingId, turns);
    } catch {
      // ignore
    }
  };

  return (
    <div className="flex flex-col h-full bg-transparent">
      {/* Section Header: Synchronized h-12 with Column 2 */}
      <div className="h-12 px-6 border-b border-white/[0.07] flex items-center justify-between bg-inherit flex-shrink-0">
        <div className="flex items-center space-x-2">
          <h2 className="text-xs font-medium text-zinc-300">
            Interactive transcript
          </h2>
          <span className="text-[10px] font-mono tabular-nums text-zinc-500 bg-white/[0.04] px-1.5 py-0.5 rounded-[4px]">
            {turns.length} turns
          </span>
        </div>
        {(enrolledProfiles.length > 0 || !voiceprintsEnabled || speakers.some((s) => s.has_voiceprint_cluster)) && (
          <button
            type="button"
            onClick={() => setShowProfiles((v) => !v)}
            className="text-[11px] font-mono text-zinc-400 hover:text-zinc-200 bg-white/[0.04] hover:bg-white/[0.08] border border-white/[0.08] px-2 py-1 rounded-[5px] flex items-center gap-1.5 transition"
          >
            <Mic className={`w-3 h-3 ${voiceprintsEnabled ? 'text-emerald-400' : 'text-zinc-500'}`} />
            <span>
              {voiceprintsEnabled ? `Voiceprints (${enrolledProfiles.length})` : 'Voiceprints Off'}
            </span>
          </button>
        )}
      </div>

      {/* Saved Workspace Voiceprints & Biometric Policy Manager */}
      {showProfiles && (
        <div className="px-6 py-2.5 border-b border-white/[0.07] bg-[#0F0F12] flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-[11px] font-mono text-zinc-500 mr-1">Saved voices:</span>
            {enrolledProfiles.length === 0 ? (
              <span className="text-[11px] text-zinc-500">None saved in workspace</span>
            ) : (
              enrolledProfiles.map((p) => (
                <span
                  key={p.id}
                  className="inline-flex items-center gap-1.5 text-[11px] font-mono text-zinc-200 bg-white/[0.04] border border-white/[0.08] px-2 py-0.5 rounded-[4px]"
                >
                  <span>{p.name}</span>
                  <span className="text-zinc-500 tabular-nums">{p.total_duration_sec}s</span>
                  <button
                    type="button"
                    onClick={() => handleDeleteProfile(p.id)}
                    title={`Delete ${p.name} voiceprint`}
                    className="text-zinc-500 hover:text-rose-400 transition"
                  >
                    <Trash2 className="w-3 h-3" />
                  </button>
                </span>
              ))
            )}
          </div>
          <button
            type="button"
            onClick={handleToggleBiometricPolicy}
            className={`text-[11px] font-mono px-2 py-0.5 rounded-[4px] border flex items-center gap-1 transition ${
              voiceprintsEnabled
                ? 'border-white/[0.1] text-zinc-300 hover:border-rose-500/40 hover:text-rose-300'
                : 'border-emerald-500/30 text-emerald-300 bg-emerald-500/10'
            }`}
            title="Enable or disable workspace biometric voiceprint storage"
          >
            <Shield className="w-3 h-3" />
            <span>{voiceprintsEnabled ? 'Disable Biometrics & Purge' : 'Enable Biometrics'}</span>
          </button>
        </div>
      )}

      {/* Detected Speakers Bar (Click any speaker to rename & optionally enroll voiceprint) */}
      {speakers.length > 0 && !isLoading && (
        <div className="px-6 py-2.5 border-b border-white/[0.07] bg-white/[0.015] space-y-2 flex-shrink-0">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-[11px] font-mono text-zinc-500 mr-1">Speakers:</span>
            {speakers.map((spk) => (
              <button
                key={spk.speaker_label}
                type="button"
                onClick={() => startEditing(spk)}
                className={`inline-flex items-center gap-1.5 px-2 py-0.5 rounded-[4px] text-[11px] font-mono border transition ${
                  editingSpeaker?.speaker_label === spk.speaker_label
                    ? 'bg-emerald-500/15 border-emerald-500/40 text-emerald-200'
                    : spk.enrolled
                    ? 'bg-emerald-500/10 border-emerald-500/25 text-emerald-300 hover:bg-emerald-500/15'
                    : 'bg-white/[0.04] border-white/[0.08] text-zinc-300 hover:bg-white/[0.08]'
                }`}
              >
                <span>{spk.speaker_label}</span>
                {spk.enrolled && (
                  <span className="text-[9px] text-emerald-400">
                    voice ID{spk.confidence > 0 && spk.confidence < 1 ? ` ${Math.round(spk.confidence * 100)}%` : ''}
                  </span>
                )}
                <Edit2 className="w-2.5 h-2.5 opacity-60" />
              </button>
            ))}
          </div>

          {editingSpeaker && (
            <form onSubmit={handleRenameSubmit} className="p-2.5 rounded-[6px] bg-[#0F0F12] border border-white/[0.1] space-y-2">
              <div className="flex items-center gap-2">
                <span className="text-[11px] font-mono text-zinc-400 shrink-0">
                  Rename {editingSpeaker.speaker_label} →
                </span>
                <input
                  type="text"
                  value={newName}
                  onChange={(e) => {
                    setNewName(e.target.value);
                    if (renameError) setRenameError(null);
                  }}
                  onKeyDown={(e) => {
                    if (e.key === 'Escape') {
                      setEditingSpeaker(null);
                      setRenameError(null);
                    }
                  }}
                  placeholder="e.g. Alan"
                  autoFocus
                  className="flex-1 min-w-0 bg-black/40 border border-white/[0.12] rounded-[4px] px-2 py-1 text-base sm:text-xs text-zinc-100 placeholder:text-zinc-600 focus:outline-none focus:border-emerald-500/50"
                />
                <button
                  type="submit"
                  disabled={isRenaming}
                  className="px-2.5 py-1 rounded-[4px] bg-emerald-500 text-zinc-950 text-[11px] font-semibold hover:bg-emerald-400 disabled:opacity-50 flex items-center gap-1"
                >
                  <Check className="w-3 h-3" />
                  <span>{isRenaming ? 'Saving...' : 'Apply'}</span>
                </button>
                <button
                  type="button"
                  onClick={() => setEditingSpeaker(null)}
                  className="p-1 text-zinc-400 hover:text-zinc-200"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              </div>

              {editingSpeaker.has_voiceprint_cluster && voiceprintsEnabled && (
                <div className="space-y-1.5 pt-1 border-t border-white/[0.06]">
                  <label className="flex items-center gap-2 text-[11px] text-zinc-300 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={saveVoiceprint}
                      onChange={(e) => setSaveVoiceprint(e.target.checked)}
                      className="rounded border-white/20 bg-black/40 text-emerald-500"
                    />
                    <span>Remember this voice for future meetings</span>
                  </label>
                  {saveVoiceprint && (
                    <label className="flex items-start gap-2 text-[11px] text-zinc-400 cursor-pointer">
                      <input
                        type="checkbox"
                        checked={consentAccepted}
                        onChange={(e) => setConsentAccepted(e.target.checked)}
                        className="mt-0.5 rounded border-white/20 bg-black/40 text-emerald-500"
                      />
                      <span>
                        I confirm speaker consent to store an acoustic voiceprint in this workspace (deletable anytime).
                      </span>
                    </label>
                  )}
                </div>
              )}

              {renameError && (
                <p className="text-[11px] text-rose-400">{renameError}</p>
              )}
            </form>
          )}
        </div>
      )}

      <div className="flex-1 overflow-y-auto">
        {isLoading ? (
          <div className="p-5 space-y-5">
            {[1, 2, 3, 4, 5].map((i) => (
              <div key={i} className="flex items-start gap-4 animate-pulse">
                <div className="w-16 h-3 bg-white/[0.04] rounded-[4px] mt-1 shrink-0" />
                <div className="flex-1 space-y-2">
                  <div className="flex items-center space-x-2">
                    <div className="w-[18px] h-[18px] rounded-[4px] bg-white/[0.06]" />
                    <div className="w-24 h-3 bg-white/[0.06] rounded-[4px]" />
                    <div className="w-16 h-3 bg-white/[0.03] rounded-[4px]" />
                  </div>
                  <div className="w-full h-8 bg-white/[0.03] rounded-[4px]" />
                </div>
              </div>
            ))}
          </div>
        ) : turns.length === 0 ? (
          <div className="flex flex-col items-center justify-center h-full text-zinc-500 text-xs py-16">
            <p>No transcript turns loaded</p>
          </div>
        ) : (
          <div>
            {turns.map((turn) => {
              const isActive = activeTurnIndex === turn.turn_index;
              const { name, role, monogram } = parseSpeaker(turn.speaker);

              return (
                <div
                  key={turn.turn_index}
                  id={`turn-${turn.turn_index}`}
                  onClick={() => onSelectTurn(turn.turn_index)}
                  className={`py-3.5 px-6 border-b border-white/[0.04] transition-colors cursor-pointer flex items-start gap-4 ${
                    isActive
                      ? 'bg-[#1a1b1e] border-l-2 border-l-emerald-400 pl-[22px]'
                      : 'hover:bg-[#1a1b1e]'
                  }`}
                >
                  {/* Left Gutter: Monospace Tabular Timestamp */}
                  <div className="w-14 shrink-0 pt-0.5 select-none">
                    <span className="font-mono tabular-nums text-[11px] text-zinc-500">
                      {turn.timestamp}
                    </span>
                  </div>

                  {/* Main Column */}
                  <div className="flex-1 min-w-0">
                    <div className="flex items-center justify-between">
                      <div className="flex items-center space-x-2">
                        <span
                          className={`w-[18px] h-[18px] rounded-[4px] text-[10px] font-mono flex items-center justify-center shrink-0 select-none ${
                            isActive
                              ? 'bg-emerald-500/10 border border-emerald-500/30 text-emerald-300'
                              : 'bg-white/[0.06] border border-white/[0.08] text-zinc-300'
                          }`}
                        >
                          {monogram}
                        </span>
                        <span className={`text-[13px] ${isActive ? 'font-semibold text-white' : 'font-medium text-zinc-200'}`}>
                          {name}
                        </span>
                        {role && (
                          <span className="text-zinc-500 text-xs">
                            · {role}
                          </span>
                        )}
                      </div>
                      <span className="font-mono text-[10px] tabular-nums text-zinc-600 select-none">
                        #{turn.turn_index}
                      </span>
                    </div>

                    <p className={`text-[13.5px] leading-relaxed font-normal mt-1.5 selection:bg-emerald-500/30 ${
                      isActive ? 'text-zinc-100' : 'text-zinc-300'
                    }`}>
                      {turn.text}
                    </p>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Synchronized Bottom Bar: Exactly lines up horizontally with Column 2 CommitBar */}
      <div className="h-14 px-6 border-t border-white/[0.07] flex items-center justify-between bg-inherit flex-shrink-0">
        <div />
        <span className="font-mono text-[11px] tabular-nums text-zinc-500">
          {turns.length} turns
        </span>
      </div>
    </div>
  );
};
