/**
 * Encode mono Float32 PCM samples into a 16-bit PCM WAV Blob.
 */
export function encodeWavBlob(samples: Float32Array, sampleRate: number): Blob {
  const buffer = new ArrayBuffer(44 + samples.length * 2);
  const view = new DataView(buffer);

  const writeString = (offset: number, str: string) => {
    for (let i = 0; i < str.length; i++) {
      view.setUint8(offset + i, str.charCodeAt(i));
    }
  };

  writeString(0, 'RIFF');
  view.setUint32(4, 36 + samples.length * 2, true);
  writeString(8, 'WAVE');
  writeString(12, 'fmt ');
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true); // PCM format
  view.setUint16(22, 1, true); // Mono
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  writeString(36, 'data');
  view.setUint32(40, samples.length * 2, true);

  let offset = 44;
  for (let i = 0; i < samples.length; i++, offset += 2) {
    const s = Math.max(-1, Math.min(1, samples[i]));
    view.setInt16(offset, s < 0 ? s * 0x8000 : s * 0x7fff, true);
  }

  return new Blob([view], { type: 'audio/wav' });
}

/**
 * Resample a mono Float32Array to 16kHz using fast step decimation.
 */
export function downsampleFloat32To16k(mono: Float32Array, fromRate: number): Float32Array {
  const targetRate = 16000;
  if (fromRate === targetRate) {
    return mono;
  }
  const ratio = fromRate / targetRate;
  const outLength = Math.max(1, Math.floor(mono.length / ratio));
  const resampled = new Float32Array(outLength);
  for (let i = 0; i < outLength; i++) {
    const srcIdx = Math.min(mono.length - 1, Math.floor(i * ratio));
    resampled[i] = mono[srcIdx];
  }
  return resampled;
}

/**
 * Downmix and resample any AudioBuffer to 16kHz mono Float32Array.
 */
function downsampleBufferTo16kMono(audioBuffer: AudioBuffer): Float32Array {
  const numChannels = audioBuffer.numberOfChannels;
  const length = audioBuffer.length;
  const mono = new Float32Array(length);

  for (let ch = 0; ch < numChannels; ch++) {
    const channelData = audioBuffer.getChannelData(ch);
    for (let i = 0; i < length; i++) {
      mono[i] += channelData[i] / Math.max(1, numChannels);
    }
  }

  return downsampleFloat32To16k(mono, audioBuffer.sampleRate);
}

export interface BrowserSegment {
  start_sec: number;
  end_sec: number;
  speaker: string;
  confidence: number;
  matched_profile: string | null;
}

export interface BrowserCluster {
  speaker_label: string;
  embedding: number[];
  sample_count: number;
  total_duration_sec: number;
  matched_profile_name: string | null;
  confidence: number;
}

export interface BrowserVoiceprintAnalysis {
  samples: Float32Array;
  segments: BrowserSegment[];
  clusters: Record<string, BrowserCluster>;
}

/**
 * Decode any browser-supported audio Blob/File to 16kHz mono Float32Array.
 */
export async function decodeBlobToMono16k(blob: Blob): Promise<Float32Array> {
  const AudioCtx = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
  if (!AudioCtx) {
    throw new Error('Web Audio API is not supported in this browser.');
  }

  const ctx = new AudioCtx();
  try {
    const arrayBuffer = await blob.arrayBuffer();
    const audioBuffer = await ctx.decodeAudioData(arrayBuffer);
    return downsampleBufferTo16kMono(audioBuffer);
  } finally {
    await ctx.close().catch(() => {});
  }
}

/**
 * Decode browser-recorded or uploaded audio (.webm, .mp3, .m4a, .ogg, .wav)
 * into a lightweight 16kHz mono PCM WAV Blob for acoustic speaker diarization.
 */
export async function convertAudioBlobToWav(blob: Blob): Promise<Blob> {
  const AudioCtx = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
  if (!AudioCtx) {
    return blob;
  }

  const mono16k = await decodeBlobToMono16k(blob);
  return encodeWavBlob(mono16k, 16000);
}

/**
 * Run VAD + 30-d voiceprint clustering inside a dedicated Web Worker off the main UI thread.
 */
export function runVoiceprintWorker(samples: Float32Array): Promise<{
  segments: BrowserSegment[];
  clusters: Record<string, BrowserCluster>;
}> {
  return new Promise((resolve, reject) => {
    const worker = new Worker(new URL('../workers/voiceprintWorker.ts', import.meta.url), {
      type: 'module',
    });
    const reqId = Date.now();
    // Send a copy of samples so the caller keeps ownership of its Float32Array if needed
    const copy = new Float32Array(samples);

    const cleanup = () => {
      worker.terminate();
    };

    worker.onmessage = (event: MessageEvent<{ id: number; ok: boolean; result?: { segments: BrowserSegment[]; clusters: Record<string, BrowserCluster> }; error?: string }>) => {
      cleanup();
      if (event.data.ok && event.data.result) {
        resolve(event.data.result);
      } else {
        reject(new Error(event.data.error || 'Voiceprint Web Worker failed'));
      }
    };

    worker.onerror = (err) => {
      cleanup();
      reject(new Error(err.message || 'Voiceprint Web Worker crashed'));
    };

    worker.postMessage({ id: reqId, samples: copy, sampleRate: 16000 }, [copy.buffer]);
  });
}

/**
 * Full browser-side decode + off-thread Web Worker VAD/voiceprint extraction.
 */
export async function analyzeAudioInBrowser(blob: Blob): Promise<BrowserVoiceprintAnalysis> {
  const samples = await decodeBlobToMono16k(blob);
  const { segments, clusters } = await runVoiceprintWorker(samples);
  return { samples, segments, clusters };
}

/**
 * Slice a long 16kHz mono Float32Array into compact windowed WAV blobs (default 4 minutes each)
 * so multi-hour recordings can be transcribed in parallel without hitting memory or payload caps.
 */
export function sliceSamplesToWavChunks(
  samples: Float32Array,
  chunkSeconds = 240
): Array<{ index: number; offsetSec: number; wavBlob: Blob }> {
  const sampleRate = 16000;
  const chunkLen = Math.max(sampleRate * 10, chunkSeconds * sampleRate);
  const chunks: Array<{ index: number; offsetSec: number; wavBlob: Blob }> = [];
  for (let start = 0, idx = 0; start < samples.length; start += chunkLen, idx++) {
    const end = Math.min(samples.length, start + chunkLen);
    if (end - start < sampleRate * 0.5) continue;
    const wavBlob = encodeWavBlob(samples.subarray(start, end), sampleRate);
    chunks.push({
      index: idx,
      offsetSec: start / sampleRate,
      wavBlob,
    });
  }
  return chunks;
}

/**
 * Trigger a browser download for a recorded audio Blob with a sanitized .wav filename.
 */
export function downloadAudioBlob(blob: Blob, titleHint: string): void {
  const safeBase = (titleHint || 'syncstate_recording')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '') || 'syncstate_recording';
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = `${safeBase}.wav`;
  document.body.appendChild(anchor);
  anchor.click();
  document.body.removeChild(anchor);
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
