from __future__ import annotations

import logging
import wave
from typing import Any, Optional

import numpy as np

logger = logging.getLogger(__name__)


def _read_wav_16k_float(wav_path: str) -> tuple[np.ndarray, int]:
    with wave.open(wav_path, "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        raw = wf.readframes(wf.getnframes())
    pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if ch > 1:
        pcm = pcm.reshape(-1, ch).mean(axis=1)
    return pcm, sr


def _hz_to_mel(hz: np.ndarray) -> np.ndarray:
    return 2595.0 * np.log10(1.0 + hz / 700.0)


def _mel_to_hz(mel: np.ndarray) -> np.ndarray:
    return 700.0 * (10.0 ** (mel / 2595.0) - 1.0)


def _mel_filterbank(sr: int, n_fft: int, n_mels: int = 32) -> np.ndarray:
    low_mel = _hz_to_mel(np.array([80.0]))[0]
    high_mel = _hz_to_mel(np.array([min(7600.0, sr / 2.0)]))[0]
    mel_pts = np.linspace(low_mel, high_mel, n_mels + 2)
    hz_pts = _mel_to_hz(mel_pts)
    bins = np.floor((n_fft + 1) * hz_pts / sr).astype(int)

    fb = np.zeros((n_mels, n_fft // 2 + 1), dtype=np.float32)
    for m in range(1, n_mels + 1):
        left, center, right = bins[m - 1], bins[m], bins[m + 1]
        if center <= left:
            center = left + 1
        if right <= center:
            right = center + 1
        for k in range(left, min(center, fb.shape[1])):
            fb[m - 1, k] = (k - left) / float(center - left)
        for k in range(center, min(right, fb.shape[1])):
            fb[m - 1, k] = (right - k) / float(right - center)
    return fb


def _extract_speaker_embedding(audio: np.ndarray, sr: int, fb: np.ndarray) -> Optional[np.ndarray]:
    from scipy.fftpack import dct

    if audio.size < int(sr * 0.25):
        return None
    # Pre-emphasis
    y = np.append(audio[0], audio[1:] - 0.97 * audio[:-1])
    frame_len = int(0.025 * sr)  # 25ms
    hop_len = int(0.010 * sr)  # 10ms
    n_fft = 512

    if y.size < frame_len:
        return None
    n_frames = 1 + (y.size - frame_len) // hop_len
    if n_frames < 5:
        return None

    indices = np.arange(frame_len)[None, :] + np.arange(n_frames)[:, None] * hop_len
    frames = y[indices] * np.hamming(frame_len)[None, :]

    # Keep voiced/higher-energy frames only
    energies = np.mean(frames ** 2, axis=1)
    thresh = max(1e-6, float(np.percentile(energies, 35)))
    frames = frames[energies >= thresh]
    if frames.shape[0] < 4:
        return None

    spec = np.abs(np.fft.rfft(frames, n=n_fft)) ** 2
    mel_energies = np.dot(spec, fb.T) + 1e-8
    log_mel = np.log(mel_energies)
    mfcc = dct(log_mel, type=2, axis=1, norm="ortho")[:, 1:21]  # 20 MFCCs (skip energy c0)
    delta = np.diff(mfcc, axis=0) if mfcc.shape[0] > 1 else np.zeros_like(mfcc)

    feat = np.concatenate(
        [
            np.mean(mfcc, axis=0),
            np.std(mfcc, axis=0),
            np.mean(delta, axis=0),
        ]
    )
    if not np.all(np.isfinite(feat)):
        return None
    return feat.astype(np.float32)


def assign_speakers_offline(
    wav_path: str,
    segments: list[dict[str, Any]],
    *,
    num_speakers: Optional[int] = None,
    max_speakers: int = 6,
) -> list[dict[str, Any]]:
    """
    Zero-token, 100% offline speaker diarization over transcribed segments.
    Extracts acoustic MFCC+delta speaker embeddings per utterance and clusters
    using cosine AgglomerativeClustering with silhouette model selection.
    """
    if len(segments) < 2:
        for seg in segments:
            seg["speaker"] = "说话人1"
        return segments

    try:
        audio, sr = _read_wav_16k_float(wav_path)
    except Exception as exc:
        logger.warning("Diarization skipped (cannot read WAV): %s", exc)
        return segments

    fb = _mel_filterbank(sr, n_fft=512, n_mels=32)
    valid_indices: list[int] = []
    embeddings: list[np.ndarray] = []

    for idx, seg in enumerate(segments):
        s_i = max(0, int(float(seg["start"]) * sr))
        e_i = min(audio.size, int(float(seg["end"]) * sr))
        emb = _extract_speaker_embedding(audio[s_i:e_i], sr, fb)
        if emb is not None:
            valid_indices.append(idx)
            embeddings.append(emb)

    if len(embeddings) < 3:
        for seg in segments:
            seg["speaker"] = "说话人1"
        return segments

    from sklearn.cluster import AgglomerativeClustering
    from sklearn.metrics import silhouette_score
    from sklearn.preprocessing import normalize

    X = normalize(np.vstack(embeddings), norm="l2")

    if num_speakers is not None and num_speakers >= 1:
        k = min(max(1, int(num_speakers)), len(embeddings))
        if k == 1:
            labels = np.zeros(len(embeddings), dtype=int)
        else:
            model = AgglomerativeClustering(n_clusters=k, metric="cosine", linkage="average")
            labels = model.fit_predict(X)
    else:
        # Automatic speaker count selection via silhouette score
        best_k = 1
        best_score = 0.14  # Minimum separation threshold to declare >1 speaker
        best_labels = np.zeros(len(embeddings), dtype=int)
        upper_k = min(max_speakers, len(embeddings) - 1)
        for k in range(2, upper_k + 1):
            try:
                model = AgglomerativeClustering(n_clusters=k, metric="cosine", linkage="average")
                cand = model.fit_predict(X)
                if len(set(cand)) < 2:
                    continue
                score = float(silhouette_score(X, cand, metric="cosine"))
                if score > best_score:
                    best_score = score
                    best_k = k
                    best_labels = cand
            except Exception:
                continue
        logger.info("Offline diarization selected %d speakers (silhouette=%.3f)", best_k, best_score)
        labels = best_labels

    # Relabel speakers in chronological order of first appearance (说话人1, 说话人2, ...)
    remap: dict[int, str] = {}
    for idx, raw_lbl in zip(valid_indices, labels):
        lbl_int = int(raw_lbl)
        if lbl_int not in remap:
            remap[lbl_int] = f"说话人{len(remap) + 1}"
        segments[idx]["speaker"] = remap[lbl_int]

    # Propagate nearest known speaker to ultra-short segments skipped during feature extraction
    last_speaker = "说话人1"
    for seg in segments:
        if seg.get("speaker"):
            last_speaker = seg["speaker"]
        else:
            seg["speaker"] = last_speaker

    return segments
