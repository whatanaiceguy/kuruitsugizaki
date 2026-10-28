"""Track scores for checks behind the report: wash, still, lattice, hollow, cut. Each is 0-100, higher is worse, read
like wash's: the share of the track in a pattern, long stretches counting fully, short ones little. spectro.py writes
them beside the picture as <name>.scores.json on every render; the report does not show them.

- wash: held pitches fading under the next notes (wash.py)
- still: nothing moves in pitch or brightness while it sounds, no sweep, bend, glide or filter move (slant.py)
- lattice: separate partials standing still in 2-8 kHz, crossed by evenly spaced hits, a grid (lattice.py); a
  description, not a fault: whether it is bad has no verdict yet, so it counts in no ranking
- hollow: hits over nothing, no band holding between them, for whole sections (hollow.py)
- cut: changes of section that are plain steps, with no drain, ramp or gap (seam.py)"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import hollow
import lattice
import seam
import slant
import streaks


def track(path: str, start: float = 0.0, end: float | None = None, wash: dict | None = None, x=None) -> dict:
    """x: the mono audio, when the caller has decoded it already"""
    x = streaks.decode(path, start, end).mean(axis=1) if x is None else x
    t, fc, S, c = streaks.load(path, start, end, x)
    dur = float(t[-1] - t[0]) + streaks.N_FFT / streaks.SR
    out = dict(path=str(path), start=start, seconds=round(dur, 1))
    if wash is not None:
        out["wash"] = dict(score=round(wash["score"], 1),
                           segs=[dict(start=round(start + s["start"], 1), end=round(start + s["end"], 1), weight=round(s["weight"], 2)) for s in wash["segs"]])
    for name, mod in (("still", slant), ("lattice", lattice), ("hollow", hollow)):
        r = mod.score(mod.curve(t, fc, S, c, x) if mod is hollow else mod.curve(t, fc, S, c), dur)
        out[name] = dict(score=round(r["score"], 1),
                         segs=[dict(start=round(s["start"], 1), end=round(s["end"], 1), weight=round(s["weight"], 2)) for s in r["segs"]])
    cut = seam.score(seam.seams(path, start, end, x))
    cut["score"] = round(cut["score"], 1)
    cut["at"] = [dict(t=round(d["t"], 1), kind=d["kind"]) for d in cut["at"]]
    out["cut"] = cut
    return out


def write(path: str, dst: Path, start: float = 0.0, end: float | None = None, wash: dict | None = None, x=None) -> dict:
    r = track(path, start, end, wash, x)
    dst.write_text(json.dumps(r, indent=1), encoding="utf-8")
    return r


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("path"); ap.add_argument("--start", type=float, default=0.0); ap.add_argument("--end", type=float, default=None)
    a = ap.parse_args()
    r = track(a.path, a.start, a.end)
    print("  ".join(f"{k} {r[k]['score']:.1f}" for k in ("still", "lattice", "hollow", "cut")))
