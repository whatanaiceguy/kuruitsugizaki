"""Lattice: a grid in the upper band (2-8 kHz): held partials that do not change, crossed by hits at even spacing.
Per window, two numbers and their product:
- regularity: the highest autocorrelation of the band's onset strength at a lag of 80-600 ms (1 = a metronome);
- held: the share of the band's bins that are separate partials standing still: in the window's median spectrum at
  least TONAL dB over the bins two either side, and the bin's quietest 20% within 6 dB of its loudest 20%. A dense
  mix fills the band with steady broadband energy too; that is not a partial and does not count."""
import argparse

import numpy as np

import streaks

WIN, HOP = 4.0, 1.0
BAND = (2000.0, 8000.0)
TONAL = 3.0           # dB a held partial stands over its neighbours
GRID = 0.05           # track score: 5 s stretches over this lattice


def curve(t, fc, S, c) -> dict:
    sel = (fc >= BAND[0]) & (fc <= BAND[1])
    flux = np.maximum(np.diff(S[:, sel], axis=0, prepend=S[:1, sel]), 0).sum(1)
    dt = t[1] - t[0]
    lags = np.arange(int(0.08 / dt), int(0.6 / dt))
    reg, held, tc = [], [], []
    for a, b, mid in streaks.windows(t, WIN, HOP):
        e = flux[a:b] - flux[a:b].mean()
        ac = np.correlate(e, e, "full")[len(e) - 1:]
        reg.append(float(ac[lags].max() / (ac[0] + 1e-9)))
        x = S[a:b][:, sel]
        p20, p80 = np.percentile(x, 20, axis=0), np.percentile(x, 80, axis=0)
        med = np.median(x, axis=0)
        side = np.convolve(np.pad(med, 2, mode="edge"), np.array([1, 1, 0, 1, 1]) / 4, "valid")
        held.append(float(((med - side > TONAL) & (p80 - p20 < 6)).mean()))
        tc.append(mid)
    reg, held = np.clip(np.array(reg), 0, 1), np.array(held)
    return dict(t=np.array(tc), regularity=reg, held=held, lattice=reg * held)


def score(r: dict, dur: float) -> dict:
    """the share of the track in grid stretches (5 s mean over GRID), 15 s counting half"""
    L = np.convolve(np.pad(r["lattice"], 2, mode="edge"), np.ones(5) / 5, "valid")
    return streaks.stretches(r["t"], L > GRID, HOP, dur, gap=2.0, half=15.0, width=4.0)


def lines(r: dict) -> list[str]:
    L = r["lattice"]
    top = np.argsort(-L)[:5]
    return [f"lattice (2-8 kHz): median {np.median(L):.2f}, 90th percentile {np.percentile(L, 90):.2f}  "
            f"(regularity median {np.median(r['regularity']):.2f} x held median {np.median(r['held']):.2f})",
            "  most grid-like: " + ", ".join(f"{int(r['t'][i] // 60)}:{r['t'][i] % 60:04.1f} {L[i]:.2f}" for i in sorted(top))]


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("path"); ap.add_argument("--start", type=float, default=0.0); ap.add_argument("--end", type=float, default=None)
    a = ap.parse_args()
    print("\n".join(lines(curve(*streaks.load(a.path, a.start, a.end)))))
