"""Streaks: the direction of every line in a spectrogram. A held note is a horizontal streak, a hit a vertical one, a
sound sweeping in pitch or brightness a slanted one. slant.py, lattice.py and hollow.py read from this.

The spectrogram is on a log-frequency axis (6 bins per octave, 100 Hz to 10 kHz) so a slope is in octaves per second.
Each point's direction comes from the local structure tensor: the smoothed products of the time and frequency
gradients. A line's slope is perpendicular to the dominant gradient; coherence says how line-like the point is."""
import sys
from pathlib import Path

import numpy as np
from scipy.fft import rfft
from scipy.ndimage import uniform_filter

sys.path.insert(0, str(Path(__file__).parent))
from spectro import SR, decode

N_FFT = 4096
HOP = 512
PER_OCT = 12
F_LO, F_HI = 100.0, 10000.0
FLAT = 1.0            # under this many octaves per second a streak is held (horizontal)
STEEP = 60.0          # over this a streak is a hit (vertical)
STAND = 6.0           # a point counts only this many dB above its surroundings (0.5 s by an octave)
COH = 0.7             # and only where it is clearly line-shaped


def logspec(x: np.ndarray):
    """frames x log-frequency bins, in dB; times of the frame centres; bin centre frequencies"""
    win = np.hanning(N_FFT)
    n = max(1, (len(x) - N_FFT) // HOP)
    f = np.fft.rfftfreq(N_FFT, 1 / SR)
    fc = F_LO * 2 ** (np.arange(int(np.log2(F_HI / F_LO) * PER_OCT) + 1) / PER_OCT)
    half = 2 ** (1 / (2 * PER_OCT))
    # a bin narrower than the FFT's spacing (the lowest ones) takes the nearest FFT bin instead of none
    idx = [np.nonzero((f >= c / half) & (f < c * half))[0] for c in fc]
    idx = [i if len(i) else np.array([int(np.argmin(np.abs(f - c)))]) for i, c in zip(idx, fc)]
    avg = np.zeros((len(f), len(fc)), dtype=np.float32)        # each log bin the mean of its FFT bins, as one product
    for j, i in enumerate(idx):
        avg[i, j] = 1 / len(i)
    out = np.empty((n, len(fc)), dtype=np.float32)
    for a in range(0, n, 4096):
        b = min(n, a + 4096)
        frames = np.lib.stride_tricks.sliding_window_view(x[a * HOP:(b - 1) * HOP + N_FFT], N_FFT)[::HOP]
        s = rfft((frames * win).astype(np.float32), axis=1, workers=-1)
        p = s.real ** 2 + s.imag ** 2
        out[a:b] = 10 * np.log10(p @ avg + 1e-12)
    t = (np.arange(n) * HOP + N_FFT / 2) / SR
    return t, fc, out


def classify(S: np.ndarray):
    """per point: slope in octaves per second, coherence, weight; and masks for held, hit, slant up, slant down"""
    gt = np.gradient(S, axis=0)
    gf = np.gradient(S, axis=1)
    jtt = uniform_filter(gt * gt, size=(9, 3))
    jff = uniform_filter(gf * gf, size=(9, 3))
    jtf = uniform_filter(gt * gf, size=(9, 3))
    phi = 0.5 * np.arctan2(2 * jtf, jtt - jff)                      # direction of the dominant gradient
    coh = np.sqrt((jtt - jff) ** 2 + 4 * jtf ** 2) / (jtt + jff + 1e-9)
    s = np.sin(phi)
    m = -np.cos(phi) / np.where(np.abs(s) < 1e-6, 1e-6, s)            # bins per frame along the streak
    slope = m / PER_OCT / (HOP / SR)                                  # octaves per second
    above = S - uniform_filter(S, size=(int(0.5 * SR / HOP), PER_OCT))
    w = np.where((above > STAND) & (coh > COH), above, 0.0)
    a = np.abs(slope)
    return dict(slope=slope, coh=coh, w=w, above=above, held=a < FLAT, hit=a > STEEP,
                up=(a >= FLAT) & (a <= STEEP) & (slope > 0), down=(a >= FLAT) & (a <= STEEP) & (slope < 0))


def load(path: str, start: float = 0.0, end: float | None = None, x: np.ndarray | None = None):
    """x: the mono audio of path from start to end when the caller has it decoded already"""
    x = decode(path, start, end).mean(axis=1) if x is None else x
    t, fc, S = logspec(x)
    return t + start, fc, S, classify(S)


def stretches(t: np.ndarray, on: np.ndarray, hop: float, dur: float, gap: float, half: float, width: float) -> dict:
    """a track score from a per-window mask, as wash scores: the stretches where `on` holds (gaps up to `gap` seconds
    bridged), each weighted by its length (`half` seconds counts half, `width` sets how fast the weight rises), as a
    percentage of the track"""
    spans, cur = [], None
    for ti, x in zip(t, on):
        if not x:
            continue
        if cur and ti - hop / 2 <= cur[1] + gap:
            cur[1] = ti + hop / 2
        else:
            if cur:
                spans.append(cur)
            cur = [ti - hop / 2, ti + hop / 2]
    if cur:
        spans.append(cur)
    segs = [dict(start=float(s), end=float(e), dur=float(e - s), weight=float(1 / (1 + np.exp(-(e - s - half) / width))))
            for s, e in spans]
    return dict(segs=segs, score=100 * sum(s["weight"] * s["dur"] for s in segs) / dur if dur else 0.0)


def windows(t: np.ndarray, length: float, hop: float):
    """frame index ranges of windows `length` seconds long every `hop` seconds, with their centre times"""
    dt = t[1] - t[0]
    n, h = max(1, int(length / dt)), max(1, int(hop / dt))
    return [(i, i + n, t[i] + length / 2) for i in range(0, len(t) - n + 1, h)]
