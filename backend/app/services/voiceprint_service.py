import io
import math
import struct
import wave
from typing import Dict, List, Optional, Tuple, Any


TARGET_SAMPLE_RATE = 16000
FRAME_SIZE = 400       # 25ms at 16kHz
HOP_SIZE = 160         # 10ms at 16kHz
NUM_MEL_BANDS = 12
EMBEDDING_DIM = 30     # 12 mel means + 12 mel stds + 2 zcr + 2 centroid + 2 pitch


def cosine_similarity(vec_a: List[float], vec_b: List[float]) -> float:
    """Compute cosine similarity between two equal-length float vectors safely."""
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    dot = 0.0
    norm_a = 0.0
    norm_b = 0.0
    for a, b in zip(vec_a, vec_b):
        dot += a * b
        norm_a += a * a
        norm_b += b * b
    denom = math.sqrt(norm_a) * math.sqrt(norm_b)
    if denom <= 1e-9 or math.isnan(denom) or math.isinf(denom):
        return 0.0
    sim = dot / denom
    if math.isnan(sim) or math.isinf(sim):
        return 0.0
    return max(-1.0, min(1.0, sim))


def normalize_vector(vec: List[float]) -> List[float]:
    """L2-normalize a vector safely."""
    norm = math.sqrt(sum(v * v for v in vec))
    if norm <= 1e-9 or math.isnan(norm) or math.isinf(norm):
        return [0.0 for _ in vec]
    return [v / norm for v in vec]


def merge_embeddings(
    existing: List[float],
    existing_weight: float,
    new_vec: List[float],
    new_weight: float,
) -> List[float]:
    """Weighted average of two embeddings followed by L2 normalization."""
    w1 = max(0.0, float(existing_weight))
    w2 = max(0.0, float(new_weight))
    total = w1 + w2
    if total <= 1e-9:
        return normalize_vector(new_vec or existing)
    merged = [(a * w1 + b * w2) / total for a, b in zip(existing, new_vec)]
    return normalize_vector(merged)


def decode_wav_mono_16k(wav_bytes: bytes) -> Tuple[List[float], int]:
    """
    Decode PCM WAV bytes into normalized mono float samples in [-1, 1]
    and downsample to ~16kHz using fast linear/step decimation.
    """
    buf = io.BytesIO(wav_bytes)
    with wave.open(buf, "rb") as wf:
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        framerate = wf.getframerate()
        nframes = wf.getnframes()
        raw = wf.readframes(nframes)

    if nframes == 0 or framerate <= 0:
        return [], TARGET_SAMPLE_RATE

    samples: List[float] = []
    if sampwidth == 1:
        # 8-bit unsigned PCM
        for i in range(0, len(raw), channels):
            acc = 0.0
            for ch in range(channels):
                acc += (raw[i + ch] - 128) / 128.0
            samples.append(acc / channels)
    elif sampwidth == 2:
        # 16-bit signed little-endian PCM
        total_shorts = len(raw) // 2
        vals = struct.unpack(f"<{total_shorts}h", raw[: total_shorts * 2])
        for i in range(0, len(vals), channels):
            acc = 0.0
            for ch in range(channels):
                if i + ch < len(vals):
                    acc += vals[i + ch] / 32768.0
            samples.append(acc / channels)
    elif sampwidth == 3:
        # 24-bit signed little-endian PCM
        step = 3 * channels
        limit = len(raw) - step + 1
        for i in range(0, limit, step):
            acc = 0.0
            for ch in range(channels):
                off = i + ch * 3
                val = int.from_bytes(raw[off : off + 3], "little", signed=True)
                acc += val / 8388608.0
            samples.append(acc / channels)
    elif sampwidth == 4:
        # 32-bit signed PCM
        total_ints = len(raw) // 4
        vals = struct.unpack(f"<{total_ints}i", raw[: total_ints * 4])
        for i in range(0, len(vals), channels):
            acc = 0.0
            for ch in range(channels):
                if i + ch < len(vals):
                    acc += vals[i + ch] / 2147483648.0
            samples.append(acc / channels)
    else:
        raise ValueError(f"Unsupported WAV sample width: {sampwidth * 8}-bit")

    if framerate == TARGET_SAMPLE_RATE:
        return samples, TARGET_SAMPLE_RATE

    # Fast integer/ratio decimation or resampling to 16kHz
    ratio = framerate / TARGET_SAMPLE_RATE
    out_len = max(1, int(len(samples) / ratio))
    resampled: List[float] = []
    n = len(samples)
    for i in range(out_len):
        idx = min(n - 1, int(i * ratio))
        resampled.append(samples[idx])
    return resampled, TARGET_SAMPLE_RATE


def segment_speech_vad(
    samples: List[float],
    sample_rate: int = TARGET_SAMPLE_RATE,
) -> List[Tuple[float, float, List[float]]]:
    """
    Lightweight Energy Voice Activity Detection (VAD).
    Returns list of (start_sec, end_sec, segment_samples).
    """
    if not samples or len(samples) < FRAME_SIZE:
        return []

    win_len = int(0.03 * sample_rate)  # 30ms energy window
    energies: List[float] = []
    for start in range(0, len(samples) - win_len + 1, win_len):
        chunk = samples[start : start + win_len]
        rms = math.sqrt(sum(s * s for s in chunk) / win_len)
        energies.append(rms)

    if not energies:
        return []

    sorted_e = sorted(energies)
    noise_floor = sorted_e[max(0, int(len(sorted_e) * 0.2))]
    peak_e = sorted_e[-1]
    if peak_e <= 1e-5:
        return []

    threshold = max(noise_floor * 2.4, peak_e * 0.08, 0.008)
    speech_flags = [e >= threshold for e in energies]

    # Hangover smoothing: bridge silence gaps <= 240ms (8 windows of 30ms)
    max_gap = 8
    i = 0
    while i < len(speech_flags):
        if speech_flags[i]:
            j = i + 1
            while j < len(speech_flags) and not speech_flags[j] and (j - i) <= max_gap:
                j += 1
            if j < len(speech_flags) and speech_flags[j]:
                for k in range(i + 1, j):
                    speech_flags[k] = True
            i = j
        else:
            i += 1

    # Extract contiguous active regions, splitting monologues at ~2.8s so speaker turns stay clean
    segments: List[Tuple[float, float, List[float]]] = []
    max_seg_windows = int(2.8 / 0.03)
    min_seg_windows = int(0.42 / 0.03)

    idx = 0
    while idx < len(speech_flags):
        if not speech_flags[idx]:
            idx += 1
            continue
        end_idx = idx
        while end_idx < len(speech_flags) and speech_flags[end_idx] and (end_idx - idx) < max_seg_windows:
            end_idx += 1
        if (end_idx - idx) >= min_seg_windows:
            s_sample = idx * win_len
            e_sample = min(len(samples), end_idx * win_len)
            segments.append((s_sample / sample_rate, e_sample / sample_rate, samples[s_sample:e_sample]))
        idx = end_idx

    # Fallback: if audio was short or continuous without clear pauses, treat whole clip as 1 segment
    if not segments and len(samples) >= FRAME_SIZE:
        segments.append((0.0, len(samples) / sample_rate, samples))

    return segments


def _hz_to_mel(hz: float) -> float:
    return 2595.0 * math.log10(1.0 + hz / 700.0)


def _mel_to_hz(mel: float) -> float:
    return 700.0 * (10.0 ** (mel / 2595.0) - 1.0)


def _build_mel_filters(sample_rate: int = TARGET_SAMPLE_RATE, n_fft: int = 256, n_mels: int = NUM_MEL_BANDS) -> List[List[Tuple[int, float]]]:
    """Precompute sparse triangular mel filterbank weights for fast pure-Python evaluation."""
    low_mel = _hz_to_mel(80.0)
    high_mel = _hz_to_mel(min(7600.0, sample_rate / 2.0))
    mel_points = [low_mel + i * (high_mel - low_mel) / (n_mels + 1) for i in range(n_mels + 2)]
    hz_points = [_mel_to_hz(m) for m in mel_points]
    bin_points = [max(1, min(n_fft // 2 - 1, int((n_fft + 1) * hz / sample_rate))) for hz in hz_points]

    filters: List[List[Tuple[int, float]]] = []
    for m in range(1, n_mels + 1):
        left, center, right = bin_points[m - 1], bin_points[m], bin_points[m + 1]
        weights: List[Tuple[int, float]] = []
        if center > left:
            for k in range(left, center):
                weights.append((k, (k - left) / (center - left)))
        weights.append((center, 1.0))
        if right > center:
            for k in range(center + 1, right + 1):
                weights.append((k, (right - k) / (right - center)))
        filters.append(weights)
    return filters


_MEL_FILTERS = _build_mel_filters()
_HAMMING_256 = [0.54 - 0.46 * math.cos(2.0 * math.pi * n / 255.0) for n in range(256)]


def _fft_mag_sq_256(frame: List[float]) -> List[float]:
    """Cooley-Tukey radix-2 FFT magnitude squared for 256 real samples (returns 129 bins)."""
    n = 256
    real = [frame[i] * _HAMMING_256[i] for i in range(n)]
    imag = [0.0] * n

    # Bit-reversal permutation
    j = 0
    for i in range(1, n):
        bit = n >> 1
        while j & bit:
            j ^= bit
            bit >>= 1
        j ^= bit
        if i < j:
            real[i], real[j] = real[j], real[i]

    length = 2
    while length <= n:
        half = length >> 1
        angle = -2.0 * math.pi / length
        w_step_r = math.cos(angle)
        w_step_i = math.sin(angle)
        for start in range(0, n, length):
            wr, wi = 1.0, 0.0
            for k in range(half):
                even_idx = start + k
                odd_idx = even_idx + half
                tr = wr * real[odd_idx] - wi * imag[odd_idx]
                ti = wr * imag[odd_idx] + wi * real[odd_idx]
                real[odd_idx] = real[even_idx] - tr
                imag[odd_idx] = imag[even_idx] - ti
                real[even_idx] += tr
                imag[even_idx] += ti
                wr, wi = wr * w_step_r - wi * w_step_i, wr * w_step_i + wi * w_step_r
        length <<= 1

    return [real[k] * real[k] + imag[k] * imag[k] for k in range(n // 2 + 1)]


def _estimate_pitch_hz(frame: List[float], sample_rate: int = TARGET_SAMPLE_RATE) -> float:
    """Fast normalized autocorrelation pitch estimate in [70Hz, 360Hz] for voiced frames."""
    min_lag = int(sample_rate / 360)  # ~44
    max_lag = min(len(frame) - 24, int(sample_rate / 70))  # ensure >= 24 overlap samples
    if max_lag <= min_lag:
        return 0.0

    best_lag = 0
    best_corr = 0.0
    for lag in range(min_lag, max_lag + 1, 2):
        corr = 0.0
        e1 = 0.0
        e2 = 0.0
        limit = len(frame) - lag
        for i in range(0, limit, 2):
            a = frame[i]
            b = frame[i + lag]
            corr += a * b
            e1 += a * a
            e2 += b * b
        denom = math.sqrt(e1 * e2)
        if denom <= 1e-7:
            continue
        norm_corr = corr / denom
        if norm_corr > best_corr:
            best_corr = norm_corr
            best_lag = lag

    if best_corr < 0.45 or best_lag == 0:
        return 0.0
    return sample_rate / best_lag


def extract_voiceprint(samples: List[float], sample_rate: int = TARGET_SAMPLE_RATE) -> List[float]:
    """
    Extract a 30-dimensional L2-normalized acoustic voiceprint embedding
    from a speech segment using Mel-band spectral statistics, ZCR, centroid, and F0 pitch.
    """
    if len(samples) < 256:
        return [0.0] * EMBEDDING_DIM

    # Pre-emphasis filter: y[n] = x[n] - 0.97 * x[n-1]
    pre = [samples[0]] + [samples[i] - 0.97 * samples[i - 1] for i in range(1, len(samples))]

    mel_frames: List[List[float]] = []
    zcr_vals: List[float] = []
    centroid_vals: List[float] = []
    pitch_vals: List[float] = []

    hop = 160  # 10ms hop
    # Subsample frames if segment is long so extraction stays < 15ms
    step = hop if len(pre) <= 48000 else hop * 2

    for start in range(0, len(pre) - 256 + 1, step):
        frame = pre[start : start + 256]
        rms = math.sqrt(sum(x * x for x in frame) / 256.0)
        if rms < 0.006:
            continue

        mag_sq = _fft_mag_sq_256(frame)
        mel_vec: List[float] = []
        for filt in _MEL_FILTERS:
            band_energy = sum(mag_sq[bin_idx] * w for bin_idx, w in filt if bin_idx < len(mag_sq))
            mel_vec.append(math.log(max(band_energy, 1e-10)))
        mel_frames.append(mel_vec)

        # Zero-crossing rate
        crossings = 0
        for i in range(1, 256):
            if (frame[i] >= 0.0) != (frame[i - 1] >= 0.0):
                crossings += 1
        zcr_vals.append(crossings / 255.0)

        # Spectral centroid (normalized 0..1)
        total_mag = sum(mag_sq[1:])
        if total_mag > 1e-9:
            weighted_sum = sum(k * mag_sq[k] for k in range(1, len(mag_sq)))
            centroid_vals.append((weighted_sum / total_mag) / (len(mag_sq) - 1))

        # Pitch on original (un-preemphasized) frame
        orig_frame = samples[start : start + 256]
        f0 = _estimate_pitch_hz(orig_frame, sample_rate)
        if f0 > 0.0:
            pitch_vals.append(f0 / 360.0)

    if not mel_frames:
        return [0.0] * EMBEDDING_DIM

    n_f = len(mel_frames)
    mel_means = [sum(f[b] for f in mel_frames) / n_f for b in range(NUM_MEL_BANDS)]
    mel_stds = [
        math.sqrt(sum((f[b] - mel_means[b]) ** 2 for f in mel_frames) / n_f)
        for b in range(NUM_MEL_BANDS)
    ]

    # Center discriminative acoustic features around typical speech midpoints so
    # different vocal tracts / pitches separate cleanly (negative vs positive directions).
    band_avg = sum(mel_means) / NUM_MEL_BANDS
    mel_means_norm = [(m - band_avg) for m in mel_means]
    mel_stds_scaled = [s * 0.35 for s in mel_stds]

    def _mean_std(vals: List[float], center: float, mean_scale: float, std_scale: float) -> Tuple[float, float]:
        if not vals:
            return 0.0, 0.0
        m = sum(vals) / len(vals)
        s = math.sqrt(sum((v - m) ** 2 for v in vals) / len(vals))
        return (m - center) * mean_scale, s * std_scale

    zcr_m, zcr_s = _mean_std(zcr_vals, 0.12, 6.0, 2.5)
    cen_m, cen_s = _mean_std(centroid_vals, 0.25, 6.0, 2.5)
    f0_m, f0_s = _mean_std(pitch_vals, 0.44, 8.0, 3.0)

    raw_vec = mel_means_norm + mel_stds_scaled + [zcr_m, zcr_s, cen_m, cen_s, f0_m, f0_s]
    return normalize_vector(raw_vec)


def encode_pcm16_wav(samples: List[float], sample_rate: int = TARGET_SAMPLE_RATE) -> bytes:
    """Encode mono float samples in [-1.0, 1.0] into 16-bit PCM WAV bytes."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        clamped = [max(-32768, min(32767, int(s * 32767.0))) for s in samples]
        wf.writeframes(struct.pack(f"<{len(clamped)}h", *clamped))
    return buf.getvalue()


class VoiceprintService:
    """
    Lightweight, CPU-only speaker diarization and cross-meeting voiceprint recognition.
    """

    PROFILE_MATCH_THRESHOLD = 0.80
    CLUSTER_MATCH_THRESHOLD = 0.87

    def _analyze_samples(
        self,
        samples: List[float],
        sr: int,
        known_profiles: List[Dict[str, Any]],
    ) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
        vad_segments = segment_speech_vad(samples, sr)

        parsed_profiles: List[Tuple[str, List[float]]] = []
        for p in known_profiles:
            emb = p.get("embedding")
            if isinstance(emb, list) and len(emb) == EMBEDDING_DIM:
                parsed_profiles.append((p["name"], normalize_vector(emb)))

        unknown_clusters: List[Dict[str, Any]] = []
        raw_items: List[Dict[str, Any]] = []

        for start_sec, end_sec, seg_samples in vad_segments:
            dur = max(0.1, end_sec - start_sec)
            emb = extract_voiceprint(seg_samples, sr)
            if not any(abs(v) > 1e-6 for v in emb):
                continue

            # 1. Check against enrolled workspace voiceprints first (with margin guard)
            best_profile_name: Optional[str] = None
            best_profile_sim = 0.0
            second_best_sim = 0.0
            for pname, pemb in parsed_profiles:
                sim = cosine_similarity(emb, pemb)
                if sim > best_profile_sim:
                    second_best_sim = best_profile_sim
                    best_profile_sim = sim
                    best_profile_name = pname
                elif sim > second_best_sim:
                    second_best_sim = sim

            passes_margin = len(parsed_profiles) < 2 or (best_profile_sim - second_best_sim) >= 0.03
            if best_profile_name and best_profile_sim >= self.PROFILE_MATCH_THRESHOLD and passes_margin:
                raw_items.append({
                    "start_sec": round(start_sec, 2),
                    "end_sec": round(end_sec, 2),
                    "dur": dur,
                    "emb": emb,
                    "speaker": best_profile_name,
                    "confidence": round(best_profile_sim, 3),
                    "matched_profile": best_profile_name,
                    "cluster_idx": None,
                })
            else:
                # 2. Online clustering against existing unknown speaker clusters in THIS meeting
                best_cluster_idx: Optional[int] = None
                best_cluster_sim = 0.0
                for c_idx, cl in enumerate(unknown_clusters):
                    sim = cosine_similarity(emb, cl["centroid"])
                    if sim > best_cluster_sim:
                        best_cluster_sim = sim
                        best_cluster_idx = c_idx

                if best_cluster_idx is not None and best_cluster_sim >= self.CLUSTER_MATCH_THRESHOLD:
                    cl = unknown_clusters[best_cluster_idx]
                    cl["centroid"] = merge_embeddings(cl["centroid"], cl["duration"], emb, dur)
                    cl["duration"] += dur
                    cl["count"] += 1
                    conf = round(best_cluster_sim, 3)
                    chosen_idx = best_cluster_idx
                else:
                    chosen_idx = len(unknown_clusters)
                    unknown_clusters.append({
                        "centroid": emb,
                        "duration": dur,
                        "count": 1,
                    })
                    conf = 1.0

                raw_items.append({
                    "start_sec": round(start_sec, 2),
                    "end_sec": round(end_sec, 2),
                    "dur": dur,
                    "emb": emb,
                    "speaker": "",
                    "confidence": conf,
                    "matched_profile": None,
                    "cluster_idx": chosen_idx,
                })

        # 2nd-pass cluster consolidation: merge drifted clusters (>= 0.89) and assign sequential Speaker 1..N
        if len(unknown_clusters) > 1:
            remap: Dict[int, int] = {}
            merged_clusters: List[Dict[str, Any]] = []
            for old_idx, cl in enumerate(unknown_clusters):
                target_idx: Optional[int] = None
                best_sim = 0.0
                for m_idx, mcl in enumerate(merged_clusters):
                    sim = cosine_similarity(cl["centroid"], mcl["centroid"])
                    if sim >= 0.92 and sim > best_sim:
                        best_sim = sim
                        target_idx = m_idx
                if target_idx is not None:
                    mcl = merged_clusters[target_idx]
                    mcl["centroid"] = merge_embeddings(mcl["centroid"], mcl["duration"], cl["centroid"], cl["duration"])
                    mcl["duration"] += cl["duration"]
                    mcl["count"] += cl["count"]
                    remap[old_idx] = target_idx
                else:
                    remap[old_idx] = len(merged_clusters)
                    merged_clusters.append(dict(cl))

            # Re-assign each unknown segment to its closest consolidated centroid
            for item in raw_items:
                if item["cluster_idx"] is not None:
                    best_m = remap[item["cluster_idx"]]
                    best_sim = cosine_similarity(item["emb"], merged_clusters[best_m]["centroid"])
                    for m_idx, mcl in enumerate(merged_clusters):
                        sim = cosine_similarity(item["emb"], mcl["centroid"])
                        if sim > best_sim and sim >= self.CLUSTER_MATCH_THRESHOLD:
                            best_sim = sim
                            best_m = m_idx
                    item["cluster_idx"] = best_m
                    item["confidence"] = round(best_sim, 3)

        # Assign clean sequential Speaker 1, Speaker 2, ... in first-appearance order
        cluster_order_label: Dict[int, str] = {}
        assigned_segments: List[Dict[str, Any]] = []
        cluster_map: Dict[str, Dict[str, Any]] = {}

        for item in raw_items:
            if item["matched_profile"]:
                label = item["speaker"]
            else:
                c_idx = int(item["cluster_idx"] or 0)
                if c_idx not in cluster_order_label:
                    cluster_order_label[c_idx] = f"Speaker {len(cluster_order_label) + 1}"
                label = cluster_order_label[c_idx]

            assigned_segments.append({
                "start_sec": item["start_sec"],
                "end_sec": item["end_sec"],
                "speaker": label,
                "confidence": item["confidence"],
                "matched_profile": item["matched_profile"],
            })

            dur = item["dur"]
            emb = item["emb"]
            matched_profile = item["matched_profile"]
            conf = item["confidence"]
            if label not in cluster_map:
                cluster_map[label] = {
                    "speaker_label": label,
                    "embedding": emb,
                    "sample_count": 1,
                    "total_duration_sec": dur,
                    "matched_profile_name": matched_profile,
                    "confidence": conf,
                }
            else:
                existing = cluster_map[label]
                existing["embedding"] = merge_embeddings(
                    existing["embedding"],
                    existing["total_duration_sec"],
                    emb,
                    dur,
                )
                existing["sample_count"] += 1
                existing["total_duration_sec"] += dur
                if matched_profile:
                    existing["matched_profile_name"] = matched_profile
                    existing["confidence"] = max(existing["confidence"], conf)

        return assigned_segments, cluster_map

    def diarize_and_identify_wav(
        self,
        wav_bytes: bytes,
        known_profiles: List[Dict[str, Any]],
    ) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
        """
        Analyze WAV audio bytes and return speaker-tagged timeline segments plus cluster summaries.
        """
        samples, sr = decode_wav_mono_16k(wav_bytes)
        return self._analyze_samples(samples, sr, known_profiles)

    def build_speaker_turn_wavs(
        self,
        wav_bytes: bytes,
        known_profiles: List[Dict[str, Any]],
        max_gap_sec: float = 1.4,
        max_turn_sec: float = 18.0,
    ) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
        """
        Diarize WAV audio, merge adjacent same-speaker segments into conversational turns,
        and slice compact PCM16 WAV bytes per turn so speech recognition never truncates long files.
        """
        samples, sr = decode_wav_mono_16k(wav_bytes)
        assigned_segments, cluster_map = self._analyze_samples(samples, sr, known_profiles)
        if not assigned_segments or not samples:
            return [], cluster_map

        merged_turns: List[Dict[str, Any]] = []
        for seg in assigned_segments:
            if (
                merged_turns
                and merged_turns[-1]["speaker"] == seg["speaker"]
                and (seg["start_sec"] - merged_turns[-1]["end_sec"]) <= max_gap_sec
                and (seg["end_sec"] - merged_turns[-1]["start_sec"]) <= max_turn_sec
            ):
                merged_turns[-1]["end_sec"] = seg["end_sec"]
                merged_turns[-1]["confidence"] = max(merged_turns[-1]["confidence"], seg["confidence"])
            else:
                merged_turns.append({
                    "start_sec": seg["start_sec"],
                    "end_sec": seg["end_sec"],
                    "speaker": seg["speaker"],
                    "confidence": seg["confidence"],
                    "matched_profile": seg.get("matched_profile"),
                })

        pad = int(0.15 * sr)
        n_total = len(samples)
        for turn in merged_turns:
            s_idx = max(0, int(turn["start_sec"] * sr) - pad)
            e_idx = min(n_total, int(turn["end_sec"] * sr) + pad)
            if e_idx > s_idx:
                turn["wav_bytes"] = encode_pcm16_wav(samples[s_idx:e_idx], sr)
            else:
                turn["wav_bytes"] = b""

        return [t for t in merged_turns if t.get("wav_bytes")], cluster_map

    def extract_clusters_from_turns(
        self,
        wav_bytes: bytes,
        turns: List[Any],
    ) -> Dict[str, Dict[str, Any]]:
        """
        Compute clean acoustic voiceprint clusters aligned to finalized turn speaker labels
        and timestamps (e.g., produced by Gemini Audio), so renaming 'Speaker 1' -> 'Marcus'
        enrolls the exact audio frames belonging to Speaker 1.
        """
        samples, sr = decode_wav_mono_16k(wav_bytes)
        if not samples or not turns:
            return {}

        def _ts_to_sec(ts: str) -> Optional[float]:
            if not ts:
                return None
            parts = [p.strip() for p in ts.split(":") if p.strip().isdigit()]
            if len(parts) == 2:
                return int(parts[0]) * 60.0 + int(parts[1])
            if len(parts) == 3:
                return int(parts[0]) * 3600.0 + int(parts[1]) * 60.0 + int(parts[2])
            return None

        total_dur = len(samples) / sr
        parsed_times: List[float] = []
        for idx, t in enumerate(turns):
            sec = _ts_to_sec(getattr(t, "timestamp", "") or (t.get("timestamp", "") if isinstance(t, dict) else ""))
            if sec is None:
                sec = idx * (total_dur / max(len(turns), 1))
            parsed_times.append(max(0.0, min(total_dur, sec)))

        cluster_map: Dict[str, Dict[str, Any]] = {}
        for idx, t in enumerate(turns):
            spk = getattr(t, "speaker", "") if not isinstance(t, dict) else t.get("speaker", "")
            spk = (spk or "").split("(")[0].strip()
            if not spk:
                continue
            start_s = parsed_times[idx]
            end_s = parsed_times[idx + 1] if idx + 1 < len(parsed_times) else total_dur
            if end_s <= start_s:
                end_s = min(total_dur, start_s + 2.5)
            # Limit single turn slice to 15s for fast embedding extraction
            end_s = min(end_s, start_s + 15.0)
            if (end_s - start_s) < 0.4:
                continue
            s_i = int(start_s * sr)
            e_i = min(len(samples), int(end_s * sr))
            seg_samples = samples[s_i:e_i]
            emb = extract_voiceprint(seg_samples, sr)
            if not any(abs(v) > 1e-6 for v in emb):
                continue
            dur = end_s - start_s
            if spk not in cluster_map:
                cluster_map[spk] = {
                    "speaker_label": spk,
                    "embedding": emb,
                    "sample_count": 1,
                    "total_duration_sec": dur,
                    "matched_profile_name": None if spk.startswith("Speaker ") else spk,
                    "confidence": 1.0,
                }
            else:
                ex = cluster_map[spk]
                ex["embedding"] = merge_embeddings(ex["embedding"], ex["total_duration_sec"], emb, dur)
                ex["sample_count"] += 1
                ex["total_duration_sec"] += dur
        return cluster_map

    def match_client_clusters(
        self,
        segments: List[Dict[str, Any]],
        clusters: Dict[str, Dict[str, Any]],
        known_profiles: List[Dict[str, Any]],
    ) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]], Dict[str, str]]:
        """
        Match browser-extracted 30-d voiceprint clusters against saved workspace profiles
        in <1ms without transmitting raw audio bytes to the server.
        Returns (updated_segments, updated_clusters, label_remap).
        """
        parsed_profiles: List[Tuple[str, List[float]]] = []
        for p in known_profiles:
            emb = p.get("embedding")
            if isinstance(emb, list) and len(emb) == EMBEDDING_DIM:
                parsed_profiles.append((p["name"], normalize_vector(emb)))

        remap: Dict[str, str] = {}
        updated_clusters: Dict[str, Dict[str, Any]] = {}

        for label, cinfo in clusters.items():
            emb = cinfo.get("embedding") or []
            norm_emb = normalize_vector(emb) if len(emb) == EMBEDDING_DIM else emb
            best_pname: Optional[str] = None
            best_sim = 0.0
            second_sim = 0.0
            for pname, pemb in parsed_profiles:
                sim = cosine_similarity(norm_emb, pemb)
                if sim > best_sim:
                    second_sim = best_sim
                    best_sim = sim
                    best_pname = pname
                elif sim > second_sim:
                    second_sim = sim

            margin_ok = len(parsed_profiles) < 2 or (best_sim - second_sim) >= 0.03
            if best_pname and best_sim >= self.PROFILE_MATCH_THRESHOLD and margin_ok:
                remap[label] = best_pname
                target_label = best_pname
                matched_profile = best_pname
                conf = round(best_sim, 3)
            else:
                target_label = label
                matched_profile = None
                conf = round(float(cinfo.get("confidence") or 1.0), 3)

            if target_label in updated_clusters:
                ex = updated_clusters[target_label]
                dur_ex = max(1.0, float(ex.get("total_duration_sec") or 1.0))
                dur_new = max(1.0, float(cinfo.get("total_duration_sec") or 1.0))
                ex["embedding"] = merge_embeddings(ex["embedding"], dur_ex, norm_emb, dur_new)
                ex["sample_count"] += int(cinfo.get("sample_count") or 1)
                ex["total_duration_sec"] += float(cinfo.get("total_duration_sec") or 0.0)
                ex["confidence"] = max(float(ex.get("confidence") or 0.0), conf)
            else:
                updated_clusters[target_label] = {
                    "speaker_label": target_label,
                    "embedding": norm_emb,
                    "sample_count": int(cinfo.get("sample_count") or 1),
                    "total_duration_sec": round(float(cinfo.get("total_duration_sec") or 0.0), 1),
                    "matched_profile_name": matched_profile,
                    "confidence": conf,
                }

        updated_segments: List[Dict[str, Any]] = []
        for seg in segments:
            orig_spk = str(seg.get("speaker") or "Speaker 1")
            mapped_spk = remap.get(orig_spk, orig_spk)
            matched_p = remap.get(orig_spk) or seg.get("matched_profile")
            updated_segments.append({
                "start_sec": round(float(seg.get("start_sec") or 0.0), 2),
                "end_sec": round(float(seg.get("end_sec") or 0.0), 2),
                "speaker": mapped_spk,
                "confidence": round(float(updated_clusters.get(mapped_spk, {}).get("confidence") or seg.get("confidence") or 1.0), 3),
                "matched_profile": matched_p,
            })

        return updated_segments, updated_clusters, remap


voiceprint_service = VoiceprintService()
