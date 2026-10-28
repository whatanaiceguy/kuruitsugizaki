"""Slant: how much of what sounds is moving in pitch or brightness while it sounds (sweeps, bends, glides, filter
moves), as the share of line energy in slanted streaks per window. Near 0: every line is a held note or a hit."""
import argparse

import numpy as np

import streaks

WIN, HOP = 2.0, 0.5
STILL = 0.08          # track score: 8 s stretches where under this share of line energy slants
SMOOTH = 8.0


def curve(t, fc, S, c) -> dict:
    vals, up, down, tc = [], [], [], []
    for a, b, mid in streaks.windows(t, WIN, HOP):
        w = c["w"][a:b]
        tot = w.sum() + 1e-9
        u, d = w[c["up"][a:b]].sum() / tot, w[c["down"][a:b]].sum() / tot
        vals.append(u + d), up.append(u), down.append(d), tc.append(mid)
    return dict(t=np.array(tc), slant=np.array(vals), up=np.array(up), down=np.array(down))


def score(r: dict, dur: float) -> dict:
    """still: the share of the track in long stretches where nothing moves in pitch or brightness (20 s counts half)"""
    k = int(SMOOTH / HOP / 2)
    s = np.convolve(np.pad(r["slant"], k, mode="edge"), np.ones(2 * k + 1) / (2 * k + 1), "valid")
    return streaks.stretches(r["t"], s < STILL, HOP, dur, gap=2.0, half=20.0, width=5.0)


def lines(r: dict) -> list[str]:
    s = r["slant"]
    top = np.argsort(-s)[:5]
    return [f"slant: median {np.median(s) * 100:.0f}%, 90th percentile {np.percentile(s, 90) * 100:.0f}% of line energy in slanted streaks "
            f"(up {np.median(r['up']) * 100:.0f}%, down {np.median(r['down']) * 100:.0f}%)",
            "  most slanted: " + ", ".join(f"{int(r['t'][i] // 60)}:{r['t'][i] % 60:04.1f} {s[i] * 100:.0f}%" for i in sorted(top))]


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("path"); ap.add_argument("--start", type=float, default=0.0); ap.add_argument("--end", type=float, default=None)
    a = ap.parse_args()
    print("\n".join(lines(curve(*streaks.load(a.path, a.start, a.end)))))
