import React, { useState, useRef, useEffect } from 'react';
import { X, FileText, AlertTriangle, Mic, MicOff, FileUp, CheckCircle, Download, Activity } from 'lucide-react';
import { api } from '../api';
import { AudioAnalyzeResponse, WorkspacePlanInfo } from '../types';
import { analyzeAudioInBrowser, downloadAudioBlob, encodeWavBlob, sliceSamplesToWavChunks } from '../utils/audioWav';

function isAudioFilename(name: string): boolean {
  const lower = name.toLowerCase();
  return ['.wav', '.mp3', '.m4a', '.webm', '.ogg'].some((ext) => lower.endsWith(ext));
}

interface Props {
  onClose: () => void;
  onIngestSuccess: (meetingId: string) => void;
  onOpenPlan?: () => void;
}

const SAMPLE_MEETING_2 = {
  meeting_title: "Sprint Planning & Stack Check (Meeting 2)",
  date: "2026-10-24",
  raw_text: `Sam (01:20): Given our sprint velocity, let's stick with MongoDB for the next 6 months to avoid schema migration delays.
Priya (02:45): The marketing campaign has been brought forward, so our target release freeze is now November 5th.
Rahul (04:10): I will deliver the Stripe webhook integration and payment gateway tests by Friday.
Sarah (05:00): I can run performance load testing on the checkout flow before Tuesday.`
};

export const IngestModal: React.FC<Props> = ({ onClose, onIngestSuccess, onOpenPlan }) => {
  const [activeTab, setActiveTab] = useState<'file' | 'mic' | 'text'>('file');
  const [workspacePlan, setWorkspacePlan] = useState<WorkspacePlanInfo | null>(null);
  const [title, setTitle] = useState('');
  const [date, setDate] = useState(new Date().toISOString().split('T')[0]);
  const [rawText, setRawText] = useState('');
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Audio Recording & Voice Analysis State
  const [isRecording, setIsRecording] = useState(false);
  const [recordedBlob, setRecordedBlob] = useState<Blob | null>(null);
  const [recordedPreviewUrl, setRecordedPreviewUrl] = useState<string | null>(null);
  const [recordDuration, setRecordDuration] = useState(0);
  const [isAnalyzingVoice, setIsAnalyzingVoice] = useState(false);
  const [voiceAnalysis, setVoiceAnalysis] = useState<AudioAnalyzeResponse | null>(null);
  const [progressState, setProgressState] = useState<{ pct: number; stage: string } | null>(null);
  const abortControllerRef = useRef<AbortController | null>(null);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const audioChunksRef = useRef<Blob[]>([]);
  const timerRef = useRef<any>(null);

  useEffect(() => {
    return () => {
      abortControllerRef.current?.abort();
    };
  }, []);

  useEffect(() => {
    if (!recordedBlob) {
      setRecordedPreviewUrl(null);
      return;
    }
    const url = URL.createObjectURL(recordedBlob);
    setRecordedPreviewUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [recordedBlob]);

  useEffect(() => {
    api.getWorkspacePlan().then(setWorkspacePlan).catch(() => {});
  }, []);

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [onClose]);

  const handleLoadSample2 = () => {
    setActiveTab('text');
    setTitle(SAMPLE_MEETING_2.meeting_title);
    setDate(SAMPLE_MEETING_2.date);
    setRawText(SAMPLE_MEETING_2.raw_text);
  };

  // Start Mic Recording
  const startRecording = async () => {
    setError(null);
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const mediaRecorder = new MediaRecorder(stream);
      mediaRecorderRef.current = mediaRecorder;
      audioChunksRef.current = [];

      mediaRecorder.ondataavailable = (e) => {
        if (e.data.size > 0) audioChunksRef.current.push(e.data);
      };

      mediaRecorder.onstop = () => {
        const audioBlob = new Blob(audioChunksRef.current, { type: 'audio/webm' });
        setRecordedBlob(audioBlob);
        stream.getTracks().forEach((track) => track.stop());
      };

      mediaRecorder.start();
      setIsRecording(true);
      setRecordDuration(0);
      timerRef.current = setInterval(() => {
        setRecordDuration((prev) => prev + 1);
      }, 1000);
    } catch (err: any) {
      setError('Microphone access denied or not supported in this browser.');
    }
  };

  const stopRecording = () => {
    if (mediaRecorderRef.current && isRecording) {
      mediaRecorderRef.current.stop();
      setIsRecording(false);
      clearInterval(timerRef.current);
    }
  };

  const formatTimer = (secs: number) => {
    const m = Math.floor(secs / 60).toString().padStart(2, '0');
    const s = (secs % 60).toString().padStart(2, '0');
    return `${m}:${s}`;
  };

  // File Drop handling
  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    if (e.dataTransfer.files && e.dataTransfer.files[0]) {
      const file = e.dataTransfer.files[0];
      setSelectedFile(file);
      setVoiceAnalysis(null);
      if (!title) setTitle(file.name.replace(/\.[^/.]+$/, ''));
    }
  };

  const handleAnalyzeAudio = async (source: Blob, labelName: string) => {
    setError(null);
    setVoiceAnalysis(null);
    setIsAnalyzingVoice(true);
    try {
      // Fast-path: extract 30-d acoustic vectors locally in Web Worker (<50ms) and post only ~2 KB JSON
      const localAnalysis = await analyzeAudioInBrowser(source);
      const result = await api.matchClientVoiceprints({
        segments: localAnalysis.segments,
        clusters: localAnalysis.clusters,
      });
      setVoiceAnalysis(result);
    } catch {
      // Fallback: server WAV analyzer if browser cannot decode codec natively
      try {
        const { convertAudioBlobToWav } = await import('../utils/audioWav');
        const wavBlob = await convertAudioBlobToWav(source);
        const baseName = labelName.replace(/\.[^/.]+$/, '') || 'audio_clip';
        const wavFile = new File([wavBlob], `${baseName}.wav`, { type: 'audio/wav' });
        const formData = new FormData();
        formData.append('file', wavFile);
        const result = await api.analyzeAudioFile(formData);
        setVoiceAnalysis(result);
      } catch (err: any) {
        setError(err?.message || 'Could not analyze audio file.');
      }
    } finally {
      setIsAnalyzingVoice(false);
    }
  };

  const handleDownloadRecordedWav = async () => {
    if (!recordedBlob) return;
    try {
      const { convertAudioBlobToWav } = await import('../utils/audioWav');
      const wavBlob = await convertAudioBlobToWav(recordedBlob);
      downloadAudioBlob(wavBlob, title || 'syncstate_recording');
    } catch {
      downloadAudioBlob(recordedBlob, title || 'syncstate_recording');
    }
  };

  const processAudioBlobAndSubmit = async (source: Blob, baseFilename: string, meetingTitle: string) => {
    abortControllerRef.current?.abort();
    const controller = new AbortController();
    abortControllerRef.current = controller;

    setProgressState({ pct: 10, stage: 'Extracting speaker voiceprints in browser...' });
    let decodedAnalysis: Awaited<ReturnType<typeof analyzeAudioInBrowser>> | null = null;
    try {
      decodedAnalysis = await analyzeAudioInBrowser(source);
    } catch {
      decodedAnalysis = null;
    }

    // Fast Cloud Mode
    const caps = await api.getMeetingCapabilities().catch(() => ({
      gemini_audio_enabled: false,
      max_upload_mb: 25,
      chunk_window_sec: 240,
    }));

    const durationSec = decodedAnalysis ? decodedAnalysis.samples.length / 16000 : 0;
    const chunkWindowSec = caps.chunk_window_sec || 240;

    // Long / multi-hour meetings (> 4 minutes): process in parallel 4-minute windows
    if (decodedAnalysis && durationSec > chunkWindowSec) {
      setProgressState({ pct: 18, stage: 'Matching workspace voiceprints...' });
      const matched = await api.matchClientVoiceprints({
        segments: decodedAnalysis.segments,
        clusters: decodedAnalysis.clusters,
      });

      const chunks = sliceSamplesToWavChunks(decodedAnalysis.samples, chunkWindowSec);
      const total = chunks.length;
      const chunkResults: Array<{ index: number; turns: any[] }> = [];
      let nextIdx = 0;
      let completed = 0;
      const concurrency = Math.min(3, total);

      const hintsJson = JSON.stringify(matched.segments || []);
      const workerRun = async () => {
        while (nextIdx < total) {
          if (controller.signal.aborted) throw new Error('Upload cancelled.');
          const myIdx = nextIdx++;
          const ch = chunks[myIdx];
          const chDuration = ch.index === total - 1 ? Math.max(1, durationSec - ch.offsetSec) : chunkWindowSec;
          const fd = new FormData();
          fd.append('file', new File([ch.wavBlob], `chunk_${ch.index}.wav`, { type: 'audio/wav' }));
          fd.append('offset_sec', String(ch.offsetSec));
          fd.append('audio_duration_sec', chDuration.toFixed(2));
          fd.append('speaker_hints_json', hintsJson);
          const resChunk = await api.transcribeAudioChunk(fd);
          chunkResults.push({ index: ch.index, turns: resChunk.turns || [] });
          completed += 1;
          const pct = Math.min(88, 22 + Math.round((completed / total) * 66));
          setProgressState({
            pct,
            stage: `Transcribing window ${completed} of ${total} in parallel...`,
          });
        }
      };

      await Promise.all(Array.from({ length: concurrency }, () => workerRun()));
      chunkResults.sort((a, b) => a.index - b.index);
      const allTurns = chunkResults.flatMap((c) => c.turns).map((t, idx) => ({
        ...t,
        turn_index: idx,
      }));
      if (!allTurns.length) {
        throw new Error('Could not transcribe any speech turns from this recording.');
      }

      setProgressState({ pct: 92, stage: 'Extracting decisions, actions & conflict audit...' });
      const res = await api.ingestMeeting({
        meeting_title: meetingTitle,
        date,
        turns: allTurns,
        speaker_clusters: decodedAnalysis.clusters,
      });
      onIngestSuccess(res.meeting_id);
      onClose();
      return;
    }

    // Short / normal meetings (<= 4 min): keep original compressed file when Gemini Audio is enabled
    // instead of inflating a 1.5 MB .mp3 into a 7 MB .wav!
    let uploadFile: File;
    const isCompressedSource =
      source instanceof File &&
      ['.mp3', '.m4a', '.webm', '.ogg'].some((ext) => source.name.toLowerCase().endsWith(ext));

    if (isCompressedSource && caps.gemini_audio_enabled && source.size <= 18 * 1024 * 1024) {
      uploadFile = source as File;
    } else if (decodedAnalysis) {
      const wavBlob = encodeWavBlob(decodedAnalysis.samples, 16000);
      uploadFile = new File([wavBlob], `${baseFilename}.wav`, { type: 'audio/wav' });
    } else if (source instanceof File) {
      uploadFile = source;
    } else {
      uploadFile = new File([source], `${baseFilename}.webm`, { type: 'audio/webm' });
    }

    const formData = new FormData();
    formData.append('file', uploadFile);
    formData.append('meeting_title', meetingTitle);
    formData.append('date', date);
    if (durationSec > 0) {
      formData.append('audio_duration_sec', durationSec.toFixed(2));
    }
    if (decodedAnalysis) {
      formData.append(
        'client_acoustic_json',
        JSON.stringify({
          segments: decodedAnalysis.segments,
          clusters: decodedAnalysis.clusters,
        })
      );
    }

    const res = await api.uploadMeetingAndPoll(
      formData,
      (pct, stage) => setProgressState({ pct, stage }),
      controller.signal
    );
    onIngestSuccess(res.meeting_id);
    onClose();
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setProgressState(null);

    const meetingTitle = title || (selectedFile ? selectedFile.name : 'Untitled Sync');

    setIsLoading(true);
    try {
      if (activeTab === 'file' && selectedFile) {
        const fname = selectedFile.name.toLowerCase();
        const isTextBased = fname.endsWith('.vtt') || fname.endsWith('.srt') || fname.endsWith('.txt') || fname.endsWith('.json');

        if (isTextBased) {
          const textContent = await selectedFile.text();
          const res = await api.ingestMeeting({
            meeting_title: meetingTitle,
            date: date,
            raw_text: textContent,
          });
          onIngestSuccess(res.meeting_id);
          onClose();
          return;
        }

        const baseName = selectedFile.name.replace(/\.[^/.]+$/, '') || 'meeting_audio';
        await processAudioBlobAndSubmit(selectedFile, baseName, meetingTitle);
      } else if (activeTab === 'mic' && recordedBlob) {
        await processAudioBlobAndSubmit(recordedBlob, 'mic_recording', meetingTitle || 'Live Standup Sync');
      } else if (activeTab === 'text') {
        if (!rawText.trim()) {
          setError('Please paste meeting dialogue or load the sample.');
          setIsLoading(false);
          return;
        }
        const res = await api.ingestMeeting({
          meeting_title: meetingTitle,
          date: date,
          raw_text: rawText,
        });
        onIngestSuccess(res.meeting_id);
        onClose();
      } else {
        setError('Please select a file or record audio before submitting.');
      }
    } catch (err: any) {
      setError(err.message || 'Failed to ingest meeting');
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-4 animate-in fade-in duration-100"
      onClick={onClose}
    >
      <div
        className="bg-[#0a0a0c] border border-white/[0.1] rounded-[10px] w-full max-w-2xl flex flex-col shadow-2xl overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div className="px-6 py-4 border-b border-white/[0.08] flex items-center justify-between bg-[#050507]">
          <div>
            <h2 className="text-sm font-semibold text-zinc-100 tracking-tight">
              Ingest meeting transcript
            </h2>
            <p className="text-xs text-zinc-400 mt-0.5">
              Upload transcript file (.vtt, .srt, audio), record microphone, or paste dialogue
            </p>
          </div>

          <button
            onClick={onClose}
            className="p-1.5 text-zinc-400 hover:text-zinc-200 hover:bg-white/[0.04] rounded-[5px] transition-colors flex items-center space-x-1"
          >
            <X className="w-4 h-4" />
            <kbd className="hidden sm:inline-block text-[10px] font-mono text-zinc-500 bg-white/[0.06] px-1.5 py-0.5 rounded-[4px] select-none ml-1">
              ESC
            </kbd>
          </button>
        </div>

        {/* Ingestion Source Tabs */}
        <div className="px-6 py-2.5 border-b border-white/[0.07] bg-[#050507] flex items-center justify-between">
          <div className="flex items-center bg-[#000000] p-0.5 rounded-[6px] border border-white/[0.08] text-xs">
            <button
              type="button"
              onClick={() => setActiveTab('file')}
              className={`px-3 py-1.5 rounded-[5px] font-medium transition-all ${
                activeTab === 'file'
                  ? 'bg-white/[0.08] text-white border border-white/[0.1] shadow-sm'
                  : 'text-zinc-400 hover:text-zinc-200'
              }`}
            >
              Upload file
            </button>

            <button
              type="button"
              onClick={() => setActiveTab('mic')}
              className={`px-3 py-1.5 rounded-[5px] font-medium transition-all ${
                activeTab === 'mic'
                  ? 'bg-white/[0.08] text-white border border-white/[0.1] shadow-sm'
                  : 'text-zinc-400 hover:text-zinc-200'
              }`}
            >
              Record audio
            </button>

            <button
              type="button"
              onClick={() => setActiveTab('text')}
              className={`px-3 py-1.5 rounded-[5px] font-medium transition-all ${
                activeTab === 'text'
                  ? 'bg-white/[0.08] text-white border border-white/[0.1] shadow-sm'
                  : 'text-zinc-400 hover:text-zinc-200'
              }`}
            >
              Paste text
            </button>
          </div>

          {workspacePlan && (
            <div className="flex items-center gap-2 text-[11px] font-mono tabular-nums text-zinc-400">
              <span>
                {workspacePlan.display_name} · {workspacePlan.audio_minutes_used_this_month.toFixed(1)}/
                {workspacePlan.max_audio_minutes_per_month}m
              </span>
              {onOpenPlan && workspacePlan.plan_tier !== 'max' && (
                <button
                  type="button"
                  onClick={() => {
                    onClose();
                    onOpenPlan();
                  }}
                  className="text-emerald-400 hover:text-emerald-300 font-sans font-medium"
                >
                  Upgrade
                </button>
              )}
            </div>
          )}
        </div>

        {/* Form Body */}
        <form onSubmit={handleSubmit} className="p-6 space-y-4 bg-[#121314]">
          {error && (
            <div className="p-3 rounded-[6px] bg-rose-500/10 border border-rose-500/20 text-xs text-rose-300 flex items-center justify-between gap-2 animate-in fade-in">
              <div className="flex items-center space-x-2">
                <AlertTriangle className="w-4 h-4 flex-shrink-0 text-rose-400" />
                <span>{error}</span>
              </div>
              {onOpenPlan && /upgrade|quota|plan|minutes/i.test(error) && (
                <button
                  type="button"
                  onClick={() => {
                    onClose();
                    onOpenPlan();
                  }}
                  className="px-2.5 py-1 rounded-[5px] bg-zinc-100 hover:bg-white text-zinc-950 font-medium text-[11px] shrink-0 transition-colors"
                >
                  View plans
                </button>
              )}
            </div>
          )}

          {/* Metadata Row */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <div>
              <label className="block text-xs font-medium text-zinc-400 mb-1">Meeting Title</label>
              <input
                type="text"
                placeholder="e.g. Architecture Alignment or Sprint Sync"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                className="w-full bg-[#0d0e10] border border-white/[0.08] rounded-[6px] px-3 py-1.5 text-xs text-zinc-200 placeholder:text-zinc-600 outline-none focus:border-white/[0.2] transition"
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-zinc-400 mb-1">Date</label>
              <input
                type="date"
                value={date}
                onChange={(e) => setDate(e.target.value)}
                className="w-full bg-[#0d0e10] border border-white/[0.08] rounded-[6px] px-3 py-1.5 text-xs text-zinc-200 outline-none focus:border-white/[0.2] transition"
              />
            </div>
          </div>

          {/* TAB 1: FILE DROPZONE */}
          {activeTab === 'file' && (
            <div className="space-y-3">
              <div
                onDragOver={(e) => e.preventDefault()}
                onDrop={handleDrop}
                className="border border-dashed border-white/[0.12] hover:border-white/[0.25] rounded-[8px] p-8 flex flex-col items-center justify-center bg-white/[0.01] hover:bg-[#1a1b1e] transition-all cursor-pointer text-center group"
                onClick={() => document.getElementById('file-upload-input')?.click()}
              >
                <input
                  id="file-upload-input"
                  type="file"
                  accept=".vtt,.srt,.txt,.json,.wav,.mp3,.webm,.m4a,.ogg"
                  className="hidden"
                  onChange={(e) => {
                    if (e.target.files && e.target.files[0]) {
                      setSelectedFile(e.target.files[0]);
                      setVoiceAnalysis(null);
                      if (!title) setTitle(e.target.files[0].name.replace(/\.[^/.]+$/, ''));
                    }
                  }}
                />
                <FileUp className="w-7 h-7 text-zinc-400 mb-2 group-hover:text-zinc-200 transition-colors" />
                {selectedFile ? (
                  <div className="space-y-1">
                    <div className="flex items-center justify-center space-x-1.5 text-xs font-medium text-emerald-400">
                      <CheckCircle className="w-4 h-4" />
                      <span>{selectedFile.name}</span>
                    </div>
                    <p className="text-[11px] font-mono tabular-nums text-zinc-500">
                      {(selectedFile.size / 1024).toFixed(1)} KB · Click to change file
                    </p>
                  </div>
                ) : (
                  <>
                    <p className="text-xs font-medium text-zinc-200">
                      Drag &amp; drop your meeting or voice file here, or browse
                    </p>
                    <p className="text-[11px] text-zinc-500 mt-1">
                      Supports <code className="text-zinc-400 font-mono">.wav</code>, <code className="text-zinc-400 font-mono">.mp3</code>, <code className="text-zinc-400 font-mono">.m4a</code>, <code className="text-zinc-400 font-mono">.webm</code>, <code className="text-zinc-400 font-mono">.ogg</code> or <code className="text-zinc-400 font-mono">.vtt</code>/<code className="text-zinc-400 font-mono">.srt</code>/<code className="text-zinc-400 font-mono">.txt</code>
                    </p>
                  </>
                )}
              </div>

              {selectedFile && isAudioFilename(selectedFile.name) && (
                <div className="flex items-center justify-between px-3 py-2 rounded-[6px] bg-white/[0.02] border border-white/[0.08]">
                  <span className="text-[11px] text-zinc-400">
                    Quick acoustic check without creating a meeting
                  </span>
                  <button
                    type="button"
                    disabled={isAnalyzingVoice}
                    onClick={() => handleAnalyzeAudio(selectedFile, selectedFile.name)}
                    className="px-2.5 py-1 rounded-[5px] bg-white/[0.06] hover:bg-white/[0.12] border border-white/[0.1] text-[11px] font-medium text-zinc-200 flex items-center space-x-1.5 transition disabled:opacity-50"
                  >
                    <Activity className="w-3.5 h-3.5 text-emerald-400" />
                    <span>{isAnalyzingVoice ? 'Analyzing voices...' : 'Analyze voice file'}</span>
                  </button>
                </div>
              )}
            </div>
          )}

          {/* TAB 2: LIVE MIC RECORDER */}
          {activeTab === 'mic' && (
            <div className="p-6 rounded-[8px] bg-white/[0.01] border border-white/[0.08] flex flex-col items-center justify-center space-y-3 text-center">
              <div className="relative">
                {isRecording && (
                  <span className="absolute -inset-1 rounded-full bg-rose-500/20 animate-ping" />
                )}
                <div
                  className={`w-12 h-12 rounded-[8px] flex items-center justify-center transition-all ${
                    isRecording
                      ? 'bg-rose-500/10 text-rose-400 border border-rose-500/30'
                      : recordedBlob
                      ? 'bg-emerald-500/10 text-emerald-400 border border-emerald-500/30'
                      : 'bg-white/[0.04] text-zinc-400 border border-white/[0.08]'
                  }`}
                >
                  <Mic className="w-5 h-5" />
                </div>
              </div>

              <div>
                <div className="font-mono tabular-nums text-2xl font-semibold text-zinc-100">
                  {formatTimer(recordDuration)}
                </div>
                <p className="text-xs text-zinc-400 mt-1">
                  {isRecording
                    ? 'Recording live audio from microphone...'
                    : recordedBlob
                    ? 'Audio recording ready to preview, download, analyze, or ingest'
                    : 'Click start to record an ad-hoc sync with your team'}
                </p>
              </div>

              {recordedPreviewUrl && !isRecording && (
                <audio controls src={recordedPreviewUrl} className="w-full max-w-md h-8" />
              )}

              <div className="flex flex-wrap items-center justify-center gap-2 pt-1">
                {!isRecording ? (
                  <button
                    type="button"
                    onClick={() => {
                      setVoiceAnalysis(null);
                      startRecording();
                    }}
                    className="px-3.5 py-1.5 bg-zinc-100 hover:bg-white text-zinc-950 rounded-[6px] text-xs font-medium flex items-center space-x-1.5 shadow-sm transition active:scale-[0.98]"
                  >
                    <Mic className="w-3.5 h-3.5" />
                    <span>{recordedBlob ? 'Re-record audio' : 'Start recording'}</span>
                  </button>
                ) : (
                  <button
                    type="button"
                    onClick={stopRecording}
                    className="px-3.5 py-1.5 bg-rose-500/10 hover:bg-rose-500/20 text-rose-300 border border-rose-500/25 rounded-[6px] text-xs font-medium flex items-center space-x-1.5 transition active:scale-[0.98]"
                  >
                    <MicOff className="w-3.5 h-3.5 text-rose-400" />
                    <span>Stop recording</span>
                  </button>
                )}

                {recordedBlob && !isRecording && (
                  <>
                    <button
                      type="button"
                      onClick={handleDownloadRecordedWav}
                      className="px-3 py-1.5 bg-white/[0.05] hover:bg-white/[0.1] border border-white/[0.1] text-zinc-200 rounded-[6px] text-xs font-medium flex items-center space-x-1.5 transition"
                    >
                      <Download className="w-3.5 h-3.5 text-zinc-400" />
                      <span>Download .wav</span>
                    </button>
                    <button
                      type="button"
                      disabled={isAnalyzingVoice}
                      onClick={() => handleAnalyzeAudio(recordedBlob, title || 'mic_recording.wav')}
                      className="px-3 py-1.5 bg-white/[0.05] hover:bg-white/[0.1] border border-white/[0.1] text-zinc-200 rounded-[6px] text-xs font-medium flex items-center space-x-1.5 transition disabled:opacity-50"
                    >
                      <Activity className="w-3.5 h-3.5 text-emerald-400" />
                      <span>{isAnalyzingVoice ? 'Analyzing...' : 'Analyze voice'}</span>
                    </button>
                  </>
                )}
              </div>
            </div>
          )}

          {/* Voice Analysis Result Strip */}
          {voiceAnalysis && (activeTab === 'file' || activeTab === 'mic') && (
            <div className="p-3 rounded-[6px] bg-[#0F0F12] border border-white/[0.1] space-y-2">
              <div className="flex items-center justify-between text-[11px]">
                <span className="font-medium text-zinc-200">
                  Acoustic voice analysis ({voiceAnalysis.speakers.length} speaker{voiceAnalysis.speakers.length === 1 ? '' : 's'} detected)
                </span>
                <span className="font-mono text-zinc-500 tabular-nums">
                  {voiceAnalysis.enrolled_profiles_count} enrolled profile{voiceAnalysis.enrolled_profiles_count === 1 ? '' : 's'} checked
                </span>
              </div>
              {voiceAnalysis.speakers.length === 0 ? (
                <p className="text-[11px] text-zinc-400">No active speech segments detected in this audio clip.</p>
              ) : (
                <div className="flex flex-wrap gap-1.5">
                  {voiceAnalysis.speakers.map((s) => (
                    <span
                      key={s.speaker_label}
                      className={`inline-flex items-center gap-1.5 px-2 py-0.5 rounded-[4px] text-[11px] font-mono border ${
                        s.matched_profile_name
                          ? 'bg-emerald-500/10 border-emerald-500/30 text-emerald-300'
                          : 'bg-white/[0.04] border-white/[0.08] text-zinc-300'
                      }`}
                    >
                      <span>{s.speaker_label}</span>
                      <span className="text-zinc-500 tabular-nums">{s.total_duration_sec}s</span>
                      {s.matched_profile_name && (
                        <span className="text-[10px] text-emerald-400 tabular-nums">
                          {Math.round(s.confidence * 100)}%
                        </span>
                      )}
                    </span>
                  ))}
                </div>
              )}
              {voiceAnalysis.segments.length > 0 && (
                <div className="max-h-24 overflow-y-auto pt-1.5 border-t border-white/[0.06] space-y-1 font-mono text-[10px] text-zinc-400 tabular-nums">
                  {voiceAnalysis.segments.map((seg, i) => (
                    <div key={i} className="flex items-center justify-between">
                      <span>
                        {seg.start_sec.toFixed(1)}s – {seg.end_sec.toFixed(1)}s
                      </span>
                      <span className={seg.matched_profile ? 'text-emerald-300' : 'text-zinc-300'}>
                        {seg.speaker} ({Math.round(seg.confidence * 100)}%)
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* TAB 3: TEXT PASTE */}
          {activeTab === 'text' && (
            <div className="space-y-3">
              <div>
                <label className="block text-xs font-medium text-zinc-400 mb-1">
                  Transcript text (Format: <code className="text-zinc-300 font-mono">Speaker (Time): Text</code>)
                </label>
                <textarea
                  rows={8}
                  placeholder={`Alex (01:15): Let's migrate to PostgreSQL.\nRahul (02:00): I'll finish the auth schema by Thursday.`}
                  value={rawText}
                  onChange={(e) => setRawText(e.target.value)}
                  className="w-full bg-[#0d0e10] border border-white/[0.08] rounded-[6px] p-3 text-xs font-mono text-zinc-200 placeholder:text-zinc-600 outline-none focus:border-white/[0.2] resize-y leading-relaxed"
                />
              </div>
            </div>
          )}

          {/* Async Pipeline Progress Bar */}
          {isLoading && progressState && (
            <div className="p-3 rounded-[6px] bg-[#0F0F12] border border-white/[0.1] space-y-1.5">
              <div className="flex items-center justify-between text-[11px] font-mono">
                <span className="text-zinc-200">{progressState.stage}</span>
                <span className="text-emerald-400 tabular-nums">{progressState.pct}%</span>
              </div>
              <div className="w-full h-1.5 rounded-full bg-white/[0.06] overflow-hidden">
                <div
                  className="h-full bg-emerald-400 transition-all duration-300"
                  style={{ width: `${Math.min(100, Math.max(5, progressState.pct))}%` }}
                />
              </div>
            </div>
          )}

          {/* Action Buttons */}
          <div className="pt-3 flex items-center justify-end space-x-2 border-t border-white/[0.07]">
            <button
              type="button"
              onClick={onClose}
              className="px-3 py-1.5 text-xs text-zinc-400 hover:text-zinc-200 hover:bg-white/[0.04] rounded-[5px] font-medium transition"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={isLoading || isRecording}
              className="px-3.5 py-1.5 text-xs bg-zinc-100 hover:bg-white text-zinc-950 rounded-[6px] font-medium flex items-center space-x-1.5 shadow-sm transition active:scale-[0.98] disabled:opacity-50 disabled:cursor-not-allowed"
            >
              <FileText className="w-3.5 h-3.5" />
              <span>{isLoading ? 'Ingesting & auditing...' : 'Ingest & run audit'}</span>
            </button>
          </div>
        </form>
      </div>
    </div>
  );
};
