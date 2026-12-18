"""Long streams (>2 h) are clipped in 2-hour segments queued one after another.

Segment 1: 0:00-2:00. Every later segment starts 5 minutes before the
previous one ended, so a moment sitting on the boundary (e.g. 1:59) is
fully inside the next segment too: 1:55-4:00, 3:55-6:00, ...
"""
SEGMENT_SECONDS = 7200.0   # 2 hours
OVERLAP_SECONDS = 300.0    # 5 minutes of the previous segment repeated


def plan(duration):
    """[(start, end), ...] covering duration; one segment if <= 2 h."""
    duration = float(duration or 0)
    if duration <= SEGMENT_SECONDS:
        return [(0.0, duration)]
    parts = []
    start = 0.0
    while True:
        end = min(duration, start + SEGMENT_SECONDS) if not parts else min(duration, parts[-1][1] + SEGMENT_SECONDS)
        parts.append((start, end))
        if end >= duration:
            return parts
        start = end - OVERLAP_SECONDS


def label(index, total, start, end):
    def hms(s):
        s = int(s)
        return "%d:%02d" % (s // 3600, (s % 3600) // 60)
    return "Segment %d/%d (%s-%s)" % (index, total, hms(start), hms(end))
