"""Hollow: hits standing over nothing, the music falling apart into a click track. Per window, how far the
500 Hz-8 kHz band drops between hits: its loud frames (90th percentile) against its quiet ones (20th), in dB.
A window counts only when real hits are there and loud (at least 3 onsets, the loud frames no more than 6 dB under
the band's usual level), and only as part of a stretch at least 2.5 s long, so a silence or one gap does not score.

A staccato middle band alone is a style: sparse dry hits over a held 808 or pad are full between the hits. So the
track score counts a window only when no band holds either: in each of 30-150 Hz, 150-500 Hz, 500 Hz-2 kHz and
2-8 kHz the quiet frames sit more than FILL dB under that band's own loud frames. Length then decides: short empty
moments between fills score next to nothing, a section with nothing under its hits scores fully."""
import argparse

import numpy as np
from scipy.ndimage import minimum_filter1d

import streaks

WIN, HOP = 1.5, 0.5
BAND = (500.0, 8000.0)
LAST = 2.5
DEEP = 10.0           # a window is hollow this many dB deep in 500 Hz-8 kHz
FILL = 8.0            # and empty when even the band that holds best between hits drops more than this
BANDS = [(30, 150), (150, 500), (500, 2000), (2000, 8000)]


def _bands(x: np.ndarray) -> np.ndarray:
    """per frame of streaks' framing, the level of each of BANDS in dB"""
    from scipy.fft import rfft
    n, hop = streaks.N_FFT, streaks.HOP
    f = np.fft.rfftfreq(n, 1 / streaks.SR)
    win = np.hanning(n).astype(np.float32)
    frames = max(1, (len(x) - n) // hop)
    out = []
    for a in range(0, frames, 4096):
        b = min(frames, a + 4096)
        s = rfft((np.lib.stride_tricks.sliding_window_view(x[a * hop:(b - 1) * hop + n], n)[::hop] * win).astype(np.float32), axis=1, workers=-1)
        p = s.real ** 2 + s.imag ** 2
        out.append(np.stack([10 * np.log10(p[:, (f >= lo) & (f < hi)].sum(1) + 1e-12) for lo, hi in BANDS], 1))
    return np.concatenate(out)


def curve(t, fc, S, c, x: np.ndarray | None = None) -> dict:
    """x: the mono audio behind S; with it, each window also gets `fill` (the band that holds best between hits, dB
    under its own hits) and the track score uses it"""
    sel = (fc >= BAND[0]) & (fc <= BAND[1])
    band = 10 * np.log10((10 ** (S[:, sel] / 10)).sum(1) + 1e-12)
    flux = np.maximum(np.diff(S[:, sel], axis=0, prepend=S[:1, sel]), 0).sum(1)
    usual = np.percentile(band, 50)
    gap = max(1, int(0.06 / (t[1] - t[0])))
    depth, tc = [], []
    for a, b, mid in streaks.windows(t, WIN, HOP):
        e, fl = band[a:b], flux[a:b]
        thr = np.median(fl) + 2 * np.median(np.abs(fl - np.median(fl)))
        peaks = [i for i in range(1, len(fl) - 1) if fl[i] > thr and fl[i] >= fl[max(0, i - gap):i + gap + 1].max()]
        ok = len(peaks) >= 3 and np.percentile(e, 90) >= usual - 6
        depth.append(float(np.percentile(e, 90) - np.percentile(e, 20)) if ok else 0.0)
        tc.append(mid)
    depth = np.array(depth)
    held = minimum_filter1d(depth, size=max(1, int(LAST / HOP)), mode="nearest")   # what lasts the whole stretch
    r = dict(t=np.array(tc), depth=held, raw=depth)
    if x is not None:
        B = _bands(x)
        fill = []
        for (a, b, _), d in zip(streaks.windows(t, WIN, HOP), depth):
            q = B[a:b]
            fill.append(float(np.max(np.percentile(q, 20, axis=0) - np.percentile(q, 90, axis=0))) if d > DEEP and len(q) else 0.0)
        r["fill"] = np.array(fill)
        r["empty"] = minimum_filter1d(((depth > DEEP) & (r["fill"] < -FILL)).astype(float), size=max(1, int(LAST / HOP)), mode="nearest") > 0
    return r


def score(r: dict, dur: float) -> dict:
    """the share of the track in stretches with hits over nothing (empty, when curve had the audio; else only deep
    in 500 Hz-8 kHz), 10 s counting half"""
    on = r["empty"] if "empty" in r else r["depth"] > DEEP
    return streaks.stretches(r["t"], on, HOP, dur, gap=1.0, half=10.0, width=2.0)


def lines(r: dict) -> list[str]:
    d = r["depth"]
    top = np.argsort(-d)[:5]
    return [f"hollow (500 Hz-8 kHz between hits, held 2.5 s): median {np.median(d):.1f} dB, 90th percentile {np.percentile(d, 90):.1f} dB",
            "  most hollow: " + ", ".join(f"{int(r['t'][i] // 60)}:{r['t'][i] % 60:04.1f} {d[i]:.0f} dB" for i in sorted(top))]


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("path"); ap.add_argument("--start", type=float, default=0.0); ap.add_argument("--end", type=float, default=None)
    a = ap.parse_args()
    print("\n".join(lines(curve(*streaks.load(a.path, a.start, a.end)))))
