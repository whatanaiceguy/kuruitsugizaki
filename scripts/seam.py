"""Seams: where a piece changes section, and how each change happens. Works on the audio alone, no tempo needed.

A change is a point where the sound over the next seconds differs from the sound over the last seconds far more than
it does around it. Each change is read as a step (everything moves at the line), a ramp (it was already under way),
or mixed, with whether silence sits at the line (gap) and how much of the sound just before is still there just
after (carry)."""
import argparse
import sys
from pathlib import Path

import numpy as np
from scipy.fft import rfft

sys.path.insert(0, str(Path(__file__).parent))
from spectro import SR, decode

N_FFT = 4096
HOP = 1024
BLOCK = 0.25          # seconds per feature block
WIDE = 4.0            # seconds each side for finding changes
APART = 6.0           # changes closer than this are one change
PCT = 85              # a change scores above this percentile of the novelty curve
STEP_X, RAMP_X = 2.0, 1.5   # times this track's typical jump across a line / drift into one
STRONG = 1.4                # a change this far over the novelty threshold is a door, not a phrase change
DRAIN = 0.2                 # share of the 4 s before with the bass under the level
GAP_DB = 30.0


def _features(x):
    win = np.hanning(N_FFT)
    n = max(1, (len(x) - N_FFT) // HOP)
    f = np.fft.rfftfreq(N_FFT, 1 / SR)
    edges = np.geomspace(30, 16000, 11)
    band_idx = [np.nonzero((f >= lo) & (f < hi))[0] for lo, hi in zip(edges[:-1], edges[1:])]
    pc_mask = (f >= 60) & (f <= 5000)
    pc = (np.round(12 * np.log2(f[pc_mask] / 440.0)) + 9).astype(int) % 12
    spec_mask = (f >= 60) & (f <= 4000)
    per = int(round(BLOCK * SR / HOP))      # the real block is per * HOP / SR seconds
    low_mask = (f > 30) & (f < 150)
    band_avg = np.zeros((len(f), len(band_idx)))
    for j, ix in enumerate(band_idx):
        band_avg[ix, j] = 1 / len(ix)
    pc_sum = np.zeros((int(pc_mask.sum()), 12))
    pc_sum[np.arange(len(pc)), pc] = 1
    bands, chroma, rms, spec, low = [], [], [], [], []
    for a in range(0, n, 2048):                 # frames in batches, each frame as before
        b = min(n, a + 2048)
        seg = np.lib.stride_tricks.sliding_window_view(x[a * HOP:(b - 1) * HOP + N_FFT], N_FFT)[::HOP]
        s = rfft((seg * win).astype(np.float32), axis=1, workers=-1)
        p = (s.real ** 2 + s.imag ** 2).astype(np.float64)
        bands.append(10 * np.log10(p @ band_avg + 1e-12))
        c = p[:, pc_mask] @ pc_sum
        chroma.append(c / (c.sum(1, keepdims=True) + 1e-12))
        rms.append(10 * np.log10(np.mean(seg ** 2, axis=1) + 1e-12))
        low.append(10 * np.log10(p[:, low_mask].sum(1) / (p.sum(1) + 1e-12) + 1e-12))
        spec.append(np.log10(p[:, spec_mask] + 1e-12))
    bands, chroma, rms, spec, low = (np.concatenate(v) for v in (bands, chroma, rms, spec, low))
    nb = len(bands) // per
    blk = lambda a: np.asarray(a)[:nb * per].reshape(nb, per, -1).mean(1)
    return blk(bands), blk(chroma), blk(np.asarray(rms)[:, None])[:, 0], blk(spec), blk(np.asarray(low)[:, None])[:, 0]


def seams(path: str, start: float = 0.0, end: float | None = None, x: np.ndarray | None = None) -> dict:
    """x: the mono audio of path from start to end when the caller has it decoded already"""
    x = decode(path, start, end).mean(axis=1) if x is None else x
    bands, chroma, lvl, spec, low = _features(x)
    blk_s = int(round(BLOCK * SR / HOP)) * HOP / SR
    feat = np.hstack([bands, chroma * 12])
    feat = (feat - feat.mean(0)) / (feat.std(0) + 1e-9)
    w, a = int(WIDE / blk_s), int(APART / blk_s)
    nov = np.zeros(len(feat))
    for i in range(w, len(feat) - w):
        nov[i] = np.linalg.norm(feat[i - w:i].mean(0) - feat[i:i + w].mean(0))
    # what is typical for this track: the jump across any 0.5 s line, and the drift of any 0.5 s from 4 s earlier
    jumps = np.array([np.linalg.norm(feat[i - 2:i].mean(0) - feat[i:i + 2].mean(0)) for i in range(18, len(feat) - 2)])
    drifts = np.array([np.linalg.norm(feat[i - 2:i].mean(0) - feat[i - 18:i - 14].mean(0)) for i in range(18, len(feat) - 2)])
    j_typ, d_typ = np.median(jumps), np.median(drifts)
    thr = np.percentile(nov[w:len(feat) - w], PCT)
    cands = [i for i in range(w, len(feat) - w) if nov[i] >= thr and nov[i] == nov[max(0, i - a):i + a + 1].max()]
    loud = np.percentile(lvl, 90)
    out = []
    for c in cands:
        lo, hi = max(2, c - 4), min(len(feat) - 2, c + 4)        # place it within 1 s on the sharpest short change
        short = [np.linalg.norm(feat[i - 2:i].mean(0) - feat[i:i + 2].mean(0)) for i in range(lo, hi)]
        b = lo + int(np.argmax(short))
        if b < 18 or b + 2 > len(feat):
            continue
        before, far, after = feat[b - 2:b].mean(0), feat[b - 18:b - 14].mean(0), feat[b:b + 2].mean(0)
        jump, drift = np.linalg.norm(after - before), np.linalg.norm(before - far)
        step = jump / (jump + drift + 1e-9)
        jn, dn = jump / j_typ, drift / d_typ
        # a ramp: over the 4 s before, the sound moves steadily toward what comes after the line
        d = np.array([np.linalg.norm(feat[i] - after) for i in range(b - 16, b)])
        trend = float(np.corrcoef(np.arange(len(d)), d)[0, 1])
        closed = float((d[:4].mean() - d[-4:].mean()) / (d[:4].mean() + 1e-9))
        ramp = trend < -0.6 and closed > 0.3
        quiet = lvl[b - 4:b + 2] < loud - GAP_DB
        gap = quiet.sum() * blk_s
        sb, sa = spec[b - 1], spec[b]
        carry = float(np.dot(sb - sb.mean(), sa - sa.mean()) / (np.linalg.norm(sb - sb.mean()) * np.linalg.norm(sa - sa.mean()) + 1e-9))
        # drain: in the 4 s before, the bass share (dB of the energy at 30-150 Hz) fell under the level (dBFS);
        # back: right after the change it is above the level again
        pre = slice(max(0, b - int(4 / blk_s)), b)
        under = low[pre] - lvl[pre]
        drain = float((under < 0).mean())
        back = bool((low[b:b + 2] - lvl[b:b + 2]).mean() > 0)
        # drain: the bass goes under the level before the line and is back over it after
        kind = ("gap" if gap >= 0.25 else "drain" if drain > DRAIN and back else "ramp" if ramp
                else "step" if jn >= STEP_X else "mixed")
        out.append(dict(t=start + b * blk_s, strength=float(nov[c] / thr), step=float(step), jump=float(jn), drift=float(dn), gap=float(gap),
                        carry=carry, level_change=float(lvl[b:b + 2].mean() - lvl[b - 2:b].mean()), kind=kind,
                        drain=drain, back=back, under=float(under.min()), trend=trend, closed=closed))
    for s in out:
        s["strong"] = s["strength"] >= STRONG
    run = best = 0
    for s in (s for s in out if s["strong"]):
        run = run + 1 if s["kind"] == "step" else 0
        best = max(best, run)
    return dict(seams=out, longest_hard=best, nov=nov)


def score(res: dict) -> dict:
    """cut: the share of the strong changes that are plain steps (a mixed one counts half); nothing moves before the
    line, nothing drains, no silence: the next section is just there"""
    doors = [s for s in res["seams"] if s["strong"]]
    cut = sum(1.0 if s["kind"] == "step" else 0.5 if s["kind"] == "mixed" else 0.0 for s in doors)
    kinds = {k: sum(s["kind"] == k for s in doors) for k in ("step", "mixed", "ramp", "drain", "gap")}
    return dict(score=100 * cut / len(doors) if doors else 0.0, doors=len(doors), kinds=kinds,
                longest_steps=res["longest_hard"], at=[dict(t=s["t"], kind=s["kind"]) for s in doors])


def _clock(s):
    return f"{int(s // 60)}:{s % 60:04.1f}"


def lines(res: dict) -> list[str]:
    ss = res["seams"]
    doors = [s for s in ss if s["strong"]]
    count = {k: sum(s["kind"] == k for s in doors) for k in ("step", "mixed", "ramp", "drain", "gap")}
    head = (f"seams: {len(doors)} strong of {len(ss)}: {count['step']} step, {count['drain']} drain, {count['ramp']} ramp, "
            f"{count['gap']} gap, {count['mixed']} mixed; longest run of steps {res['longest_hard']}")
    rows = [f"{'*' if s['strong'] else ' '} {_clock(s['t']):>7}  {s['kind']:5s}  jump x{s['jump']:.1f}  trend {s['trend']:+.2f}  closed {s['closed'] * 100:3.0f}%  carry {s['carry']:+.2f}  gap {s['gap']:.2f} s  "
            f"level {s['level_change']:+5.1f} dB  drain {s['drain'] * 100:3.0f}%{' back' if s['back'] else '     '}  strength {s['strength']:.2f}" for s in ss]
    return [head] + rows


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("--start", type=float, default=0.0)
    ap.add_argument("--end", type=float, default=None)
    a = ap.parse_args()
    print("\n".join(lines(seams(a.path, a.start, a.end))))
