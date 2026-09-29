"""Liveness gaps (FR-013, SC-005). Pure: takes receive times, returns gaps."""


def gaps(times_ms, since_ms: int, until_ms: int, threshold_ms: int = 300_000):
    """Spans in [since_ms, until_ms] longer than threshold_ms with no signal.

    The window edges count: silence from since_ms to the first signal, and from the last signal
    to until_ms (an agent that is dead right now), are gaps too.
    """
    points = sorted(t for t in times_ms if since_ms <= t <= until_ms)
    edges = [since_ms, *points, until_ms]
    return [(a, b) for a, b in zip(edges, edges[1:]) if b - a > threshold_ms]
