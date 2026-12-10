const TARGET_SAMPLE_RATE = 16000;
const NUM_MEL_BANDS = 12;
const CLUSTER_MATCH_THRESHOLD = 0.87;
const CLUSTER_MERGE_THRESHOLD = 0.92;

interface WorkerAnalyzeRequest {
  id: number;
  samples: Float32Array;
  sampleRate?: number;
}

interface WorkerSegment {
  start_sec: number;
  end_sec: number;
  speaker: string;
  confidence: number;
  matched_profile: string | null;
}

interface WorkerCluster {
  speaker_label: string;
  embedding: number[];
  sample_count: number;
  total_duration_sec: number;
  matched_profile_name: string | null;
  confidence: number;
}

function normalizeVector(vec: number[]): number[] {
  let normSq = 0;
  for (let i = 0; i < vec.length; i++) normSq += vec[i] * vec[i];
  const norm = Math.sqrt(normSq);
  if (norm <= 1e-9 || !Number.isFinite(norm)) return vec.map(() => 0);
  return vec.map((v) => v / norm);
}

function cosineSimilarity(a: number[], b: number[]): number {
  if (!a.length || a.length !== b.length) return 0;
  let dot = 0;
  let na = 0;
  let nb = 0;
  for (let i = 0; i < a.length; i++) {
    dot += a[i] * b[i];
    na += a[i] * a[i];
    nb += b[i] * b[i];
  }
  const denom = Math.sqrt(na) * Math.sqrt(nb);
  if (denom <= 1e-9 || !Number.isFinite(denom)) return 0;
  const sim = dot / denom;
  return Number.isFinite(sim) ? Math.max(-1, Math.min(1, sim)) : 0;
}

function mergeEmbeddings(a: number[], wA: number, b: number[], wB: number): number[] {
  const wa = Math.max(0, wA);
  const wb = Math.max(0, wB);
  const total = wa + wb;
  if (total <= 1e-9) return normalizeVector(b.length ? b : a);
  const out = new Array<number>(a.length);
  for (let i = 0; i < a.length; i++) {
    out[i] = (a[i] * wa + b[i] * wb) / total;
  }
  return normalizeVector(out);
}

function hzToMel(hz: number): number {
  return 2595 * Math.log10(1 + hz / 700);
}

function melToHz(mel: number): number {
  return 700 * (Math.pow(10, mel / 2595) - 1);
}

const MEL_FILTERS: Array<Array<[number, number]>> = (() => {
  const nFft = 256;
  const lowMel = hzToMel(80);
  const highMel = hzToMel(7600);
  const melPts: number[] = [];
  for (let i = 0; i < NUM_MEL_BANDS + 2; i++) {
    melPts.push(lowMel + (i * (highMel - lowMel)) / (NUM_MEL_BANDS + 1));
  }
  const bins = melPts.map((m) =>
    Math.max(1, Math.min(nFft / 2 - 1, Math.floor(((nFft + 1) * melToHz(m)) / TARGET_SAMPLE_RATE)))
  );
  const filters: Array<Array<[number, number]>> = [];
  for (let m = 1; m <= NUM_MEL_BANDS; m++) {
    const left = bins[m - 1];
    const center = bins[m];
    const right = bins[m + 1];
    const weights: Array<[number, number]> = [];
    for (let k = left; k < center; k++) {
      weights.push([k, (k - left) / Math.max(1, center - left)]);
    }
    weights.push([center, 1]);
    for (let k = center + 1; k <= right; k++) {
      weights.push([k, (right - k) / Math.max(1, right - center)]);
    }
    filters.push(weights);
  }
  return filters;
})();

const HAMMING_256 = Float64Array.from({ length: 256 }, (_, n) => 0.54 - 0.46 * Math.cos((2 * Math.PI * n) / 255));
const FFT_REAL = new Float64Array(256);
const FFT_IMAG = new Float64Array(256);
const FFT_MAG_SQ = new Float64Array(129);

function computeFftMagSq256(frame: Float32Array, offset: number): Float64Array {
  const n = 256;
  for (let i = 0; i < n; i++) {
    FFT_REAL[i] = frame[offset + i] * HAMMING_256[i];
    FFT_IMAG[i] = 0;
  }

  let j = 0;
  for (let i = 1; i < n; i++) {
    let bit = n >> 1;
    while (j & bit) {
      j ^= bit;
      bit >>= 1;
    }
    j ^= bit;
    if (i < j) {
      const tr = FFT_REAL[i];
      FFT_REAL[i] = FFT_REAL[j];
      FFT_REAL[j] = tr;
    }
  }

  for (let len = 2; len <= n; len <<= 1) {
    const half = len >> 1;
    const angle = (-2 * Math.PI) / len;
    const wStepR = Math.cos(angle);
    const wStepI = Math.sin(angle);
    for (let start = 0; start < n; start += len) {
      let wr = 1;
      let wi = 0;
      for (let k = 0; k < half; k++) {
        const evenIdx = start + k;
        const oddIdx = evenIdx + half;
        const tr = wr * FFT_REAL[oddIdx] - wi * FFT_IMAG[oddIdx];
        const ti = wr * FFT_IMAG[oddIdx] + wi * FFT_REAL[oddIdx];
        FFT_REAL[oddIdx] = FFT_REAL[evenIdx] - tr;
        FFT_IMAG[oddIdx] = FFT_IMAG[evenIdx] - ti;
        FFT_REAL[evenIdx] += tr;
        FFT_IMAG[evenIdx] += ti;
        const nextWr = wr * wStepR - wi * wStepI;
        wi = wr * wStepI + wi * wStepR;
        wr = nextWr;
      }
    }
  }

  for (let k = 0; k <= 128; k++) {
    FFT_MAG_SQ[k] = FFT_REAL[k] * FFT_REAL[k] + FFT_IMAG[k] * FFT_IMAG[k];
  }
  return FFT_MAG_SQ;
}

function estimatePitchHz(samples: Float32Array, offset: number): number {
  const minLag = Math.floor(TARGET_SAMPLE_RATE / 360);
  const maxLag = Math.min(256 - 24, Math.floor(TARGET_SAMPLE_RATE / 70));
  if (maxLag <= minLag) return 0;

  let bestLag = 0;
  let bestCorr = 0;
  for (let lag = minLag; lag <= maxLag; lag += 2) {
    let corr = 0;
    let e1 = 0;
    let e2 = 0;
    const limit = 256 - lag;
    for (let i = 0; i < limit; i += 2) {
      const a = samples[offset + i];
      const b = samples[offset + i + lag];
      corr += a * b;
      e1 += a * a;
      e2 += b * b;
    }
    const denom = Math.sqrt(e1 * e2);
    if (denom <= 1e-7) continue;
    const normCorr = corr / denom;
    if (normCorr > bestCorr) {
      bestCorr = normCorr;
      bestLag = lag;
    }
  }
  if (bestCorr < 0.45 || bestLag === 0) return 0;
  return TARGET_SAMPLE_RATE / bestLag;
}

function segmentSpeechVAD(samples: Float32Array): Array<{ startSec: number; endSec: number; startSample: number; endSample: number }> {
  if (samples.length < 400) return [];
  const winLen = Math.floor(0.03 * TARGET_SAMPLE_RATE);
  const energies: number[] = [];
  for (let s = 0; s + winLen <= samples.length; s += winLen) {
    let sumSq = 0;
    for (let i = 0; i < winLen; i++) {
      const v = samples[s + i];
      sumSq += v * v;
    }
    energies.push(Math.sqrt(sumSq / winLen));
  }
  if (!energies.length) return [];

  const sorted = [...energies].sort((a, b) => a - b);
  const noiseFloor = sorted[Math.max(0, Math.floor(sorted.length * 0.2))];
  const peak = sorted[sorted.length - 1];
  if (peak <= 1e-5) return [];

  const threshold = Math.max(noiseFloor * 2.4, peak * 0.08, 0.008);
  const flags = energies.map((e) => e >= threshold);

  // Bridge gaps <= 240ms
  const maxGap = 8;
  for (let i = 0; i < flags.length; i++) {
    if (!flags[i]) continue;
    let j = i + 1;
    while (j < flags.length && !flags[j] && j - i <= maxGap) j++;
    if (j < flags.length && flags[j]) {
      for (let k = i + 1; k < j; k++) flags[k] = true;
    }
    i = j - 1;
  }

  const segments: Array<{ startSec: number; endSec: number; startSample: number; endSample: number }> = [];
  const maxSegWin = Math.floor(2.8 / 0.03);
  const minSegWin = Math.floor(0.42 / 0.03);

  let idx = 0;
  while (idx < flags.length) {
    if (!flags[idx]) {
      idx++;
      continue;
    }
    let endIdx = idx;
    while (endIdx < flags.length && flags[endIdx] && endIdx - idx < maxSegWin) {
      endIdx++;
    }
    if (endIdx - idx >= minSegWin) {
      const sSample = idx * winLen;
      const eSample = Math.min(samples.length, endIdx * winLen);
      segments.push({
        startSec: sSample / TARGET_SAMPLE_RATE,
        endSec: eSample / TARGET_SAMPLE_RATE,
        startSample: sSample,
        endSample: eSample,
      });
    }
    idx = endIdx;
  }

  if (!segments.length && samples.length >= 400) {
    segments.push({
      startSec: 0,
      endSec: samples.length / TARGET_SAMPLE_RATE,
      startSample: 0,
      endSample: samples.length,
    });
  }
  return segments;
}

function extractVoiceprint(samples: Float32Array, startSample: number, endSample: number): number[] {
  const len = endSample - startSample;
  if (len < 256) return new Array(30).fill(0);

  const pre = new Float32Array(len);
  pre[0] = samples[startSample];
  for (let i = 1; i < len; i++) {
    pre[i] = samples[startSample + i] - 0.97 * samples[startSample + i - 1];
  }

  const melSum = new Float64Array(NUM_MEL_BANDS);
  const melSqSum = new Float64Array(NUM_MEL_BANDS);
  let frameCount = 0;
  const zcrVals: number[] = [];
  const cenVals: number[] = [];
  const pitchVals: number[] = [];

  const step = len <= 48000 ? 160 : 320;
  for (let pos = 0; pos + 256 <= len; pos += step) {
    let sumSq = 0;
    for (let i = 0; i < 256; i++) sumSq += pre[pos + i] * pre[pos + i];
    if (Math.sqrt(sumSq / 256) < 0.006) continue;

    const magSq = computeFftMagSq256(pre, pos);
    for (let b = 0; b < NUM_MEL_BANDS; b++) {
      let bandEnergy = 0;
      const filt = MEL_FILTERS[b];
      for (let f = 0; f < filt.length; f++) {
        bandEnergy += magSq[filt[f][0]] * filt[f][1];
      }
      const logE = Math.log(Math.max(bandEnergy, 1e-10));
      melSum[b] += logE;
      melSqSum[b] += logE * logE;
    }
    frameCount++;

    let crossings = 0;
    for (let i = 1; i < 256; i++) {
      if (pre[pos + i] >= 0 !== pre[pos + i - 1] >= 0) crossings++;
    }
    zcrVals.push(crossings / 255);

    let totalMag = 0;
    let weightedSum = 0;
    for (let k = 1; k < magSq.length; k++) {
      totalMag += magSq[k];
      weightedSum += k * magSq[k];
    }
    if (totalMag > 1e-9) {
      cenVals.push(weightedSum / totalMag / (magSq.length - 1));
    }

    const f0 = estimatePitchHz(samples, startSample + pos);
    if (f0 > 0) pitchVals.push(f0 / 360);
  }

  if (frameCount === 0) return new Array(30).fill(0);

  const melMeans = new Array<number>(NUM_MEL_BANDS);
  const melStds = new Array<number>(NUM_MEL_BANDS);
  let bandAvg = 0;
  for (let b = 0; b < NUM_MEL_BANDS; b++) {
    const m = melSum[b] / frameCount;
    melMeans[b] = m;
    bandAvg += m;
    const variance = Math.max(0, melSqSum[b] / frameCount - m * m);
    melStds[b] = Math.sqrt(variance) * 0.35;
  }
  bandAvg /= NUM_MEL_BANDS;
  for (let b = 0; b < NUM_MEL_BANDS; b++) melMeans[b] -= bandAvg;

  const meanStd = (vals: number[], center: number, meanScale: number, stdScale: number): [number, number] => {
    if (!vals.length) return [0, 0];
    let m = 0;
    for (let i = 0; i < vals.length; i++) m += vals[i];
    m /= vals.length;
    let sq = 0;
    for (let i = 0; i < vals.length; i++) {
      const d = vals[i] - m;
      sq += d * d;
    }
    return [(m - center) * meanScale, Math.sqrt(sq / vals.length) * stdScale];
  };

  const [zcrM, zcrS] = meanStd(zcrVals, 0.12, 6, 2.5);
  const [cenM, cenS] = meanStd(cenVals, 0.25, 6, 2.5);
  const [f0M, f0S] = meanStd(pitchVals, 0.44, 8, 3);

  return normalizeVector([...melMeans, ...melStds, zcrM, zcrS, cenM, cenS, f0M, f0S]);
}

function analyzeAudioSamples(samples: Float32Array): {
  segments: WorkerSegment[];
  clusters: Record<string, WorkerCluster>;
} {
  const vadSegs = segmentSpeechVAD(samples);
  const unknownClusters: Array<{ centroid: number[]; duration: number; count: number }> = [];
  const rawItems: Array<{
    startSec: number;
    endSec: number;
    dur: number;
    emb: number[];
    confidence: number;
    clusterIdx: number;
  }> = [];

  for (const seg of vadSegs) {
    const dur = Math.max(0.1, seg.endSec - seg.startSec);
    const emb = extractVoiceprint(samples, seg.startSample, seg.endSample);
    if (!emb.some((v) => Math.abs(v) > 1e-6)) continue;

    let bestIdx = -1;
    let bestSim = 0;
    for (let cIdx = 0; cIdx < unknownClusters.length; cIdx++) {
      const sim = cosineSimilarity(emb, unknownClusters[cIdx].centroid);
      if (sim > bestSim) {
        bestSim = sim;
        bestIdx = cIdx;
      }
    }

    let chosenIdx: number;
    let conf: number;
    if (bestIdx >= 0 && bestSim >= CLUSTER_MATCH_THRESHOLD) {
      const cl = unknownClusters[bestIdx];
      cl.centroid = mergeEmbeddings(cl.centroid, cl.duration, emb, dur);
      cl.duration += dur;
      cl.count += 1;
      chosenIdx = bestIdx;
      conf = Number(bestSim.toFixed(3));
    } else {
      chosenIdx = unknownClusters.length;
      unknownClusters.push({ centroid: emb, duration: dur, count: 1 });
      conf = 1.0;
    }

    rawItems.push({
      startSec: Number(seg.startSec.toFixed(2)),
      endSec: Number(seg.endSec.toFixed(2)),
      dur,
      emb,
      confidence: conf,
      clusterIdx: chosenIdx,
    });
  }

  // 2nd-pass cluster consolidation
  if (unknownClusters.length > 1) {
    const remap: Record<number, number> = {};
    const mergedClusters: Array<{ centroid: number[]; duration: number; count: number }> = [];
    for (let oldIdx = 0; oldIdx < unknownClusters.length; oldIdx++) {
      const cl = unknownClusters[oldIdx];
      let targetIdx = -1;
      let bestSim = 0;
      for (let mIdx = 0; mIdx < mergedClusters.length; mIdx++) {
        const sim = cosineSimilarity(cl.centroid, mergedClusters[mIdx].centroid);
        if (sim >= CLUSTER_MERGE_THRESHOLD && sim > bestSim) {
          bestSim = sim;
          targetIdx = mIdx;
        }
      }
      if (targetIdx >= 0) {
        const mcl = mergedClusters[targetIdx];
        mcl.centroid = mergeEmbeddings(mcl.centroid, mcl.duration, cl.centroid, cl.duration);
        mcl.duration += cl.duration;
        mcl.count += cl.count;
        remap[oldIdx] = targetIdx;
      } else {
        remap[oldIdx] = mergedClusters.length;
        mergedClusters.push({ ...cl });
      }
    }

    for (const item of rawItems) {
      let bestM = remap[item.clusterIdx];
      let bestSim = cosineSimilarity(item.emb, mergedClusters[bestM].centroid);
      for (let mIdx = 0; mIdx < mergedClusters.length; mIdx++) {
        const sim = cosineSimilarity(item.emb, mergedClusters[mIdx].centroid);
        if (sim > bestSim && sim >= CLUSTER_MATCH_THRESHOLD) {
          bestSim = sim;
          bestM = mIdx;
        }
      }
      item.clusterIdx = bestM;
      item.confidence = Number(bestSim.toFixed(3));
    }
  }

  const labelByCluster: Record<number, string> = {};
  const segments: WorkerSegment[] = [];
  const clusters: Record<string, WorkerCluster> = {};

  for (const item of rawItems) {
    if (!(item.clusterIdx in labelByCluster)) {
      labelByCluster[item.clusterIdx] = `Speaker ${Object.keys(labelByCluster).length + 1}`;
    }
    const label = labelByCluster[item.clusterIdx];

    segments.push({
      start_sec: item.startSec,
      end_sec: item.endSec,
      speaker: label,
      confidence: item.confidence,
      matched_profile: null,
    });

    if (!(label in clusters)) {
      clusters[label] = {
        speaker_label: label,
        embedding: item.emb,
        sample_count: 1,
        total_duration_sec: item.dur,
        matched_profile_name: null,
        confidence: item.confidence,
      };
    } else {
      const ex = clusters[label];
      ex.embedding = mergeEmbeddings(ex.embedding, ex.total_duration_sec, item.emb, item.dur);
      ex.sample_count += 1;
      ex.total_duration_sec += item.dur;
    }
  }

  for (const key of Object.keys(clusters)) {
    clusters[key].total_duration_sec = Number(clusters[key].total_duration_sec.toFixed(1));
  }

  return { segments, clusters };
}

const workerScope = globalThis as unknown as {
  onmessage: ((event: MessageEvent<WorkerAnalyzeRequest>) => void) | null;
  postMessage: (message: unknown) => void;
};

workerScope.onmessage = (event: MessageEvent<WorkerAnalyzeRequest>) => {
  const { id, samples } = event.data;
  try {
    const result = analyzeAudioSamples(samples);
    workerScope.postMessage({ id, ok: true, result });
  } catch (err) {
    workerScope.postMessage({ id, ok: false, error: err instanceof Error ? err.message : 'Worker DSP failed' });
  }
};
