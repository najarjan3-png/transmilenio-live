"""Experimental pure travel-time model; no network or paid services.

A segment is a directed pair of consecutive stops on a verified route pattern.
Only completed observed traversals enter the model. Caller must map GPS to
the correct route pattern and reject uncertain stop crossings.
"""
from dataclasses import dataclass
from statistics import median
import math

@dataclass(frozen=True)
class Traversal:
    vehicle: str
    segment: tuple[str, str, str]
    entered_at: float
    exited_at: float

def estimate_segment(segment, observations, now, baseline_seconds):
    if not math.isfinite(baseline_seconds) or baseline_seconds <= 0:
        raise ValueError("positive baseline required")
    latest = {}
    for o in observations:
        duration = o.exited_at - o.entered_at
        if (o.segment != segment or not o.vehicle or not 0 <= now-o.exited_at <= 1200
                or not 10 <= duration <= 1800):
            continue
        prev = latest.get(o.vehicle)
        if prev is None or o.exited_at > prev.exited_at:
            latest[o.vehicle] = o
    durations = [o.exited_at-o.entered_at for o in latest.values()]
    if len(durations) < 3:
        return {"seconds": baseline_seconds, "source":"baseline", "samples":len(durations),
                "congestion":"unknown", "range_seconds":None}
    observed = median(durations)
    spread = median(abs(x-observed) for x in durations)
    # Heuristic range, NOT a calibrated prediction interval.
    width = max(30, observed*0.2, 2*spread)
    ratio = observed / baseline_seconds
    return {"seconds": observed, "source":"observed", "samples":len(durations),
            "congestion":"slower_than_baseline" if ratio >= 1.4 else "faster_than_baseline" if ratio <= 0.75 else "near_baseline",
            "range_seconds":[max(0, observed-width), observed+width]}

def estimate_path(segments, observations, now, baselines):
    observations = list(observations)
    results = [estimate_segment(s, observations, now, baselines[s]) for s in segments]
    return {"seconds":sum(r["seconds"] for r in results),
            "observed_segments":sum(r["source"]=="observed" for r in results),
            "total_segments":len(results), "segments":results,
            "note":"Experimental estimate from segment entry, not a validated live ETA."}
