"""Two-pass moment selection for AutoClipping.

The mechanism follows the clip-selection design published by OpenShorts
(docs/architecture/clip-selection.md, MIT) — it is re-implemented here in
original code, adapted to Neon's word-timed transcript, instead of copying
their file. The idea, in one paragraph:

1. Cut the transcript into ~90 s windows aligned to sentence boundaries, so
   a moment is never sliced in half mid-window.
2. Score EVERY window (never "pick up to 3 per batch"), then take the global
   top N as the shortlist. Per-batch caps starve short sources and let a
   trailing batch of one window in by arithmetic instead of merit.
3. A detail pass turns each shortlisted window into exact 15-60 s cuts with a
   predicted score, snapped to word boundaries. The clip floor is enforced
   in code: if the detail pass comes back short, the next-best windows are
   tried for the difference. An empty answer is accepted — padding with
   filler is worse than a short list.
4. The count scales with the source length (one clip per 5 minutes past half
   an hour, max 60), so a long stream does not come back with the same 6-12
   clips as a 15-minute video.

Why this replaces peak-only selection: Neon's old path shortlists from audio
and motion peaks (loudness jumps, raised voices) and only then lets the LLM
judge those peaks. Loud is not interesting — a quiet joke, insight or
reversal never even reaches the judge, and with no model at all the score is
pure audio activity, which is why clips came out "common" and under 50. Here
the transcript is judged across the WHOLE video first; audio energy is one
feature inside the window score, not the gatekeeper.

Scoring has two backends. The local scorer is free and offline: hook
markers, questions, numbers, speech density and a filler penalty. The LLM
scorer batches windows to one model call per batch and validates the JSON;
any window the model fails on falls back to its local score, never to zero.
"""
import math
import os
import re

# --- Tunables (same bands OpenShorts publishes; env-overridable where noted)
WINDOW_SECONDS = 90.0
OVERLAP_SECONDS = 30.0
WINDOW_TOLERANCE = 1.25          # a window may close up to 1.25x to end on a sentence
DETAIL_GROUP = 10                # windows one detail call reads
CLIP_LONG_SECONDS_PER_CLIP = 300  # one clip per 5 minutes past half an hour
CLIP_MAX_PER_JOB = 60
SCORE_BATCH_SIZE = 8             # windows per LLM scoring call

_HOOK_WORDS = (
    'but', 'actually', 'instead', 'why', 'how', 'because', 'wait', 'wrong',
    'mistake', 'never', 'finally', 'imagine', 'secret', 'lekin', 'kyun',
    'kaise', 'galti', 'pata', 'achanak', 'stuck', 'whole time', 'silence',
    'impact', 'isliye', 'police', 'keys',
)
_FILLER_PHRASES = (
    'like and subscribe', 'hit the bell', 'follow me', 'we will start soon',
    'give me a minute', 'welcome back everyone', 'thanks for watching',
    'smash that', 'link in the description', 'sponsor',
)
_STOPWORDS = set('''a an the and or of in to about for on it is was are this that with
from as at by be he she they we you i my his her their our your not no yes so if then
than but when where what how why who which will would can could should just like get got
hai hai hai ke ki ka ko se mein ne bhi aur ya toh phir abhi'''.split())


# --- Transcript segments ---------------------------------------------------

def segments_from_words(words, gap_seconds=0.8):
    """Group word-timed words into sentence-like segments.

    Words are Neon's ``{'start', 'end', 'text'}`` dicts. A segment ends at
    sentence-ending punctuation or at a speech gap of ``gap_seconds`` or
    more. Returns ``[(start, end, text), ...]`` in time order.
    """
    cleaned = []
    for w in words or []:
        try:
            text = str(w.get('text') or '').strip()
            start, end = float(w.get('start', 0)), float(w.get('end', 0))
        except (AttributeError, TypeError, ValueError):
            continue
        if text and end > start:
            cleaned.append((start, end, text))
    if not cleaned:
        return []
    segments, current = [], [cleaned[0]]
    for prev, word in zip(cleaned, cleaned[1:]):
        boundary = (prev[2][-1] in '.?!।' or
                    word[0] - prev[1] >= gap_seconds)
        if boundary:
            segments.append(_join(current))
            current = [word]
        else:
            current.append(word)
    segments.append(_join(current))
    return segments


def _join(words):
    return (words[0][0], words[-1][1], ' '.join(w[2] for w in words))


# --- Pass 1: windows ---------------------------------------------------------

def build_windows(segments, duration, window_seconds=WINDOW_SECONDS,
                  overlap_seconds=OVERLAP_SECONDS):
    """Score windows aligned to segment boundaries.

    Windows grow segment by segment to roughly ``window_seconds`` (up to
    ``WINDOW_TOLERANCE``x for the closing segment) and the next window starts
    about ``overlap_seconds`` before the previous end, also snapped to a
    segment start. A moment is never cut in half mid-window.
    """
    segs = [(float(s), float(e), str(t)) for s, e, t in (segments or [])
            if str(t).strip() and float(e) > float(s)]
    if not segs:
        return []
    windows, index, i, n = [], 1, 0, len(segs)
    while i < n:
        w_start = segs[i][0]
        j = i
        while (j + 1 < n and
               segs[j + 1][1] - w_start <= window_seconds * WINDOW_TOLERANCE):
            j += 1
            if segs[j][1] - w_start >= window_seconds:
                break
        w_end = segs[j][1]
        windows.append({
            'id': 'window_%03d' % index,
            'start': round(w_start, 3),
            'end': round(w_end, 3),
            'text': ' '.join(s[2] for s in segs[i:j + 1]),
        })
        index += 1
        if j >= n - 1:
            break
        target = w_end - overlap_seconds
        k = i + 1
        while k <= j and segs[k][0] < target:
            k += 1
        i = max(k, i + 1)
    return windows


def score_batches(windows, batch_size):
    """Split windows into near-equal scoring batches.

    Near-equal, not a plain stride: a trailing batch of one window would
    return that window whatever its score, because a per-batch cap cannot
    filter a batch of one. Equal batches also keep each score comparable,
    since a window judged alone is judged against nothing.
    """
    windows = list(windows or [])
    n = len(windows)
    if not n:
        return []
    size = max(1, int(batch_size or 1))
    n_batches = max(1, -(-n // size))
    base, extra = divmod(n, n_batches)
    out, start = [], 0
    for index in range(n_batches):
        take = base + (1 if index < extra else 0)
        batch = windows[start:start + take]
        start += take
        if batch:
            out.append(batch)
    return out


# --- Counts: floor and ceiling ----------------------------------------------

def _env_number(name, default):
    try:
        return max(0.0, float(os.environ.get(name, '') or default))
    except ValueError:
        return float(default)


def max_clips_per_job():
    """The most clips one job delivers (``CLIP_MAX_PER_JOB``, 60)."""
    return max(1, int(_env_number('CLIP_MAX_PER_JOB', CLIP_MAX_PER_JOB)))


def targets_pinned():
    """Whether the count was set from outside (``CLIP_TARGET_MIN``/``MAX``):
    then nothing here adds to it."""
    return bool(os.environ.get('CLIP_TARGET_MIN') or
                os.environ.get('CLIP_TARGET_MAX'))


def length_floor(video_duration):
    """The clips a source this long gives at least: one per
    ``CLIP_LONG_SECONDS_PER_CLIP`` (300 s; 0 turns it off), up to
    ``max_clips_per_job``. 0 while the fixed band already covers the source
    (half an hour is six clips either way) or when the count is pinned."""
    try:
        seconds = float(video_duration or 0)
    except (TypeError, ValueError):
        return 0
    per = _env_number('CLIP_LONG_SECONDS_PER_CLIP', CLIP_LONG_SECONDS_PER_CLIP)
    if per <= 0 or targets_pinned():
        return 0
    n = int(seconds // per)
    return min(max_clips_per_job(), n) if n > 6 else 0


def shortlist_target(video_duration):
    """How many scored windows the detail pass should get.

    Scales with duration, floored at 3 so a short source still gets a
    choice. Up to half an hour it stops at 10. Past that it follows
    ``length_floor``: five windows for every three clips of the floor, which
    is the share of a group of ten the detail pass is asked to turn into
    clips, so the floor is reachable without making every shortlisted window
    yield one.
    """
    try:
        seconds = float(video_duration or 0)
    except (TypeError, ValueError):
        seconds = 0.0
    base = max(3, min(10, int(seconds // 90) + 2))
    return max(base, math.ceil(length_floor(seconds) * 5 / 3))


def clip_count_targets(n_windows):
    """``(low, high)`` clips to ask the detail pass for, given the shortlist
    size. The floor grows with the material: 3 windows -> 3, 5 -> 4, 10+ -> 6.
    The ceiling lets a rich window yield more than one without inviting
    padding. ``CLIP_TARGET_MIN``/``MAX`` override both.
    """
    n = max(1, int(n_windows or 1))
    low = max(2, min(6, n // 2 + 2))
    high = min(12, max(4, n * 2))
    low = min(low, high)

    def _override(name, current):
        raw = os.environ.get(name)
        if not raw:
            return current
        try:
            return max(1, int(raw))
        except ValueError:
            return current

    low = _override('CLIP_TARGET_MIN', low)
    high = _override('CLIP_TARGET_MAX', high)
    return low, max(low, high)


def detail_groups(shortlist):
    """The shortlist in the groups the detail pass reads, one call each.

    One group when it fits in ``DETAIL_GROUP`` windows. A longer shortlist
    goes in video order in near-equal groups, so each call covers one stretch
    of the video and the clips come from all of it.
    """
    shortlist = list(shortlist or [])
    if len(shortlist) <= DETAIL_GROUP:
        return [shortlist] if shortlist else []

    def start(w):
        try:
            return float(w.get('start') or 0)
        except (AttributeError, TypeError, ValueError):
            return 0.0
    return score_batches(sorted(shortlist, key=start), DETAIL_GROUP)


def detail_plan(shortlist):
    """``(groups, bands, min_clips, max_clips)`` for the detail pass."""
    groups = detail_groups(shortlist)
    if not groups:
        low, high = clip_count_targets(0)
        return [], [], low, high
    bands = [clip_count_targets(len(g)) for g in groups]
    if len(groups) == 1:
        return groups, bands, bands[0][0], bands[0][1]
    cap = max_clips_per_job()
    low = min(cap, sum(b[0] for b in bands))
    high = max(low, min(cap, sum(b[1] for b in bands)))
    return groups, bands, low, high


def clip_duration_bounds():
    """The clip length band (seconds) selection enforces: 15-60 by default,
    ``CLIP_MIN_SECONDS``/``CLIP_MAX_SECONDS`` override it. Clamped to
    platform-sane limits so bad input degrades instead of breaking the job.
    """
    def _read(name, default):
        try:
            return float(os.environ.get(name, ''))
        except ValueError:
            return default

    lo = _read('CLIP_MIN_SECONDS', 15.0)
    hi = _read('CLIP_MAX_SECONDS', 60.0)
    lo = min(max(lo, 5.0), 175.0)
    hi = min(max(hi, 10.0), 180.0)
    if hi < lo + 5.0:
        hi = min(180.0, lo + 5.0)
    return round(lo, 3), round(hi, 3)


# --- Trimming and dedupe -----------------------------------------------------

def _score(item):
    try:
        return float(item.get('predicted_score') or 0)
    except (TypeError, ValueError, AttributeError):
        return 0.0


def trim_to_best(clips, max_clips):
    """Cut an over-long detail result down to ``max_clips`` BY SCORE.

    The detail pass hands clips back in transcript order, so slicing the
    list keeps the EARLIEST clips rather than the best ones — the more
    generous the model is, the more of the video disappears. Rank by
    ``predicted_score`` instead; ties keep transcript order, and the
    survivors come back in transcript order.
    """
    max_clips = max(1, int(max_clips or 1))
    clips = list(clips or [])
    if len(clips) <= max_clips:
        return clips
    indexed = list(enumerate(clips))
    best = sorted(indexed, key=lambda p: _score(p[1]), reverse=True)[:max_clips]
    return [clip for _, clip in sorted(best, key=lambda p: p[0])]


def dedupe_overlapping(clips, ratio=0.25):
    """Drop clips that overlap an already-kept clip by ``ratio`` of the
    shorter one, keeping the higher ``predicted_score`` (earlier on a tie).

    0.25, not 0.5: two clips sharing 25 s of 59 s (42%) both survived the
    old bar and the same punchline came out twice in one batch.
    """
    def _span(c):
        try:
            return float(c.get('start', 0)), float(c.get('end', 0))
        except (TypeError, ValueError, AttributeError):
            return 0.0, 0.0

    indexed = list(enumerate(clips or []))
    kept = []
    for idx, clip in sorted(indexed, key=lambda p: (-_score(p[1]), p[0])):
        s, e = _span(clip)
        clash = False
        for _, other in kept:
            os_, oe = _span(other)
            overlap = min(e, oe) - max(s, os_)
            shorter = max(1e-6, min(e - s, oe - os_))
            if overlap > 0 and overlap / shorter >= ratio:
                clash = True
                break
        if not clash:
            kept.append((idx, clip))
    return [c for _, c in sorted(kept, key=lambda p: p[0])]


def snap_to_words(start, end, words, video_duration,
                  min_duration=15.0, max_duration=60.0,
                  search_window=1.5, max_lead=0.35, max_tail=0.45):
    """Snap proposed clip boundaries onto real word boundaries plus a bit of
    the surrounding silence. Word-level timestamps are ground truth — cuts
    land in pauses instead of mid-word.

    ``words`` are Neon's ``{'start', 'end', 'text'}`` dicts for the whole
    video, sorted by start. Returns ``(start, end)``; falls back to the
    input when no words are nearby or snapping cannot satisfy the bounds.
    """
    original = (round(float(start), 3), round(float(end), 3))
    if not words:
        return original
    starts, ends = [], []
    for w in words:
        try:
            starts.append(float(w.get('s', w.get('start', 0))))
            ends.append(float(w.get('e', w.get('end', 0))))
        except (AttributeError, TypeError, ValueError):
            continue
    if not starts:
        return original

    new_start = float(start)
    candidates = [s for s in starts if abs(s - new_start) <= search_window]
    if candidates:
        word_start = min(candidates, key=lambda s: abs(s - new_start))
        prev_ends = [e for e in ends if e <= word_start]
        lead = min(max_lead, max(0.0, word_start - max(prev_ends)) / 2) if prev_ends else max_lead
        new_start = max(0.0, word_start - lead)

    new_end = float(end)
    candidates = [e for e in ends if abs(e - new_end) <= search_window]
    if candidates:
        word_end = min(candidates, key=lambda e: abs(e - new_end))
        next_starts = [s for s in starts if s >= word_end]
        tail = min(max_tail, max(0.0, min(next_starts) - word_end) / 2) if next_starts else max_tail
        new_end = min(float(video_duration), word_end + tail)

    if new_end - new_start < min_duration:
        target = new_start + min_duration
        later = sorted(e for e in ends if e >= target)
        if later and later[0] - new_start <= max_duration:
            new_end = min(float(video_duration), later[0] + 0.2)
        else:
            return original
    if new_end - new_start > max_duration:
        target = new_start + max_duration
        earlier = [e for e in ends if new_start < e <= target]
        new_end = (max(earlier) + 0.2) if earlier else target
        new_end = min(new_end, new_start + max_duration, float(video_duration))

    if new_end <= new_start or new_end - new_start < min_duration:
        return original
    return (round(new_start, 3), round(new_end, 3))


# --- Pass 1 scoring ----------------------------------------------------------

def score_window_local(text, audio_energy=None):
    """Free, offline score 0-100 for one window of transcript.

    Hook markers (questions, contrasts, revelations, numbers, named
    things), speech density and a clear payoff count for a moment; filler
    and sponsor reads count against it. Audio energy, when given (0-1),
    is only a ±2 tie-breaker between windows with similar words — never
    the score.
    """
    text = str(text or '')
    lower = text.casefold()
    words = re.findall(r'\w+', lower)
    n = len(words)
    if n < 4:
        return 0.0
    score = 35.0                                    # a coherent window starts mid-table
    score += 14.0 * min(1.0, len(re.findall(r'\?', text)) / 2.0)
    score += 8.0 * min(1.0, len(re.findall(r'!', text)) / 2.0)
    markers = sum(1 for cue in _HOOK_WORDS
                  if re.search(r'(?<!\w)' + re.escape(cue) + r'(?!\w)', lower))
    score += 4.0 * min(5, markers)
    score += 3.0 * min(3, len(re.findall(r'\d+(?:[.,]\d+)?', text)))
    caps = len(re.findall(r'\b[A-Z][a-z]{2,}\b', text))
    score += 2.0 * min(4, caps)
    density = n / max(1.0, len(text) / 5.0)         # words per ~second of reading
    score += 5.0 * min(1.0, max(0.0, density - 0.5))
    if any(p in lower for p in _FILLER_PHRASES):
        score -= 25.0
    if audio_energy is not None:
        try:
            score += 4.0 * (float(audio_energy) - 0.5)   # ±2 at most: loudness only breaks ties
        except (TypeError, ValueError):
            pass
    return round(max(0.0, min(100.0, score)), 1)


def score_windows_local(windows, audio=None):
    """``{window_id: score}`` for every window, free and offline."""
    out = {}
    for w in windows or []:
        energy = None
        if audio is not None:
            try:
                energy = float(audio.get(w.get('id')))
            except (AttributeError, TypeError, ValueError):
                energy = None
        out[w.get('id')] = score_window_local(w.get('text', ''), energy)
    return out


_SCORE_PROMPT = (
    'Score each transcript window 0-100 for how likely it is to hold a short '
    'video moment a stranger keeps watching and shares: a clear hook, a '
    'complete moment with a payoff, emotion or a surprise. Quiet funny '
    'dialogue, a specific insight, an unexpected reversal, a revealing '
    'opinion and a complete story can score as highly as action. Penalize '
    'repetition, filler, sponsor reads, generic shouting and incomplete '
    'thoughts. Score the window on its own words, not the video around it.\n'
    '{windows}\n'
    'Reply ONLY with JSON: {{"scores": [{{"id": "window_001", "score": 0-100, '
    '"reason": "one short line"}}]}} — one entry per window, same ids, same order.'
)


def score_windows_llm(model, windows, local_fallback=True):
    """Score windows with the model, one call per near-equal batch.

    Returns ``{window_id: (score, reason)}``. A window the model fails on
    falls back to its local score when ``local_fallback`` is set — never to
    zero, so one bad call cannot delete a good moment from the shortlist.
    """
    import llm
    windows = list(windows or [])
    if not windows or not model:
        return {w.get('id'): (score_window_local(w.get('text', '')), 'local')
                for w in windows}
    local = score_windows_local(windows)
    out = {}
    for batch in score_batches(windows, SCORE_BATCH_SIZE):
        listing = '\n'.join('[%s %.1f-%.1f] %s' % (
            w.get('id'), w.get('start', 0), w.get('end', 0),
            (w.get('text') or '')[:1200]) for w in batch)
        try:
            payload = {'model': model,
                       'prompt': _SCORE_PROMPT.format(windows=listing),
                       'stream': False, 'format': 'json',
                       'options': {'temperature': 0.2, 'num_predict': 600}}
            data = llm.parse_json(llm.complete(model, payload))
            rows = data.get('scores') if isinstance(data, dict) else None
            if not isinstance(rows, list):
                raise ValueError('no scores list')
            seen = set()
            for row in rows:
                if not isinstance(row, dict):
                    continue
                wid = row.get('id')
                try:
                    value = float(row.get('score'))
                except (TypeError, ValueError):
                    continue
                if wid in local and 0 <= value <= 100:
                    out[wid] = (round(value, 1), str(row.get('reason') or '')[:120])
                    seen.add(wid)
            for w in batch:
                if w.get('id') not in seen and local_fallback:
                    out[w.get('id')] = (local[w.get('id')], 'local fallback')
        except Exception:
            if local_fallback:
                for w in batch:
                    out[w.get('id')] = (local[w.get('id')], 'local fallback')
    return out


# --- Pass 2: detail cuts -----------------------------------------------------

_DETAIL_PROMPT = (
    'These are the best windows of one video. For EACH window propose exact '
    'short clips a stranger would keep watching: 15-60 seconds, starting on '
    'the hook (the first surprising, funny or important line), ending on a '
    'payoff, never mid-sentence, never mid-word. Start/end are seconds from '
    'the START OF THE VIDEO. Give each clip a predicted_score 0-100, a hook '
    'of 5-9 words taken from the clip itself, and a title of at most 7 words. '
    'Propose at most {per} clips per window and {total} in total. Return '
    'clips in video order. Do not pad: a window with nothing worth cutting '
    'returns no clips.\n'
    '{windows}\n'
    'Reply ONLY with JSON: {{"clips": [{{"window": "window_001", "start": 0.0, '
    '"end": 0.0, "predicted_score": 0-100, "hook": "...", "title": "..."}}]}}'
)


def _words_in(words, start, end):
    """Words overlapping ``[start, end)`` — a cut must contain real speech."""
    n = 0
    for w in words or []:
        try:
            s, e = float(w.get('start', 0)), float(w.get('end', 0))
        except (AttributeError, TypeError, ValueError):
            continue
        if e > start and s < end:
            n += 1
    return n


def _local_detail(window, words, duration, lo, hi):
    """One cut from a window without a model: the best sentence run inside
    it, by local merit, snapped to word boundaries."""
    text = window.get('text') or ''
    sentences = [s.strip() for s in re.split(r'[.!?।\n]+', text) if len(s.split()) >= 3]
    if not sentences:
        return None
    start = float(window.get('start', 0))
    if _words_in(words, start, float(window.get('end', start))) < 8:
        return None                 # too little speech to make a real clip

    def merit(sentence):
        low = sentence.casefold()
        cues = sum(1 for cue in _HOOK_WORDS
                   if re.search(r'(?<!\w)' + re.escape(cue) + r'(?!\w)', low))
        return cues * 4 + low.count('?') * 5 + low.count('!') * 3 + min(3, len(re.findall(r'\d+', sentence)))

    best = max(sentences, key=merit)
    # Find where the best sentence starts inside the window text.
    at = text.find(best)
    offset = len(text[:max(0, at)].split()) if at >= 0 else 0
    span_words = [w for w in (words or [])
                  if float(w.get('start', 0)) >= start - 0.5]
    if not span_words:
        return None
    # Walk word-by-word from the window start to the sentence, then take a
    # 15-60 s span that covers it.
    idx = min(offset, max(0, len(span_words) - 1))
    cut_start = float(span_words[idx].get('start', start))
    cut_end = cut_start + max(lo, min(hi, 30.0))
    snapped = snap_to_words(cut_start, cut_end, words, duration, lo, hi)
    if snapped[1] - snapped[0] < lo:
        return None
    return {'window': window.get('id'), 'start': snapped[0], 'end': snapped[1],
            'predicted_score': score_window_local(text),
            'hook': best[:80], 'title': ' '.join(best.split()[:7])}


def plan_cuts(windows, words, duration, model=None, per_window=2):
    """Detail pass: exact cuts for shortlisted windows.

    Returns cuts sorted by ``predicted_score`` (best first), each with
    ``start``/``end`` snapped to word boundaries inside the 15-60 s band.
    With a model, one call per detail group; without one, the local detail
    rule. Windows that yield nothing are skipped — never padded.
    """
    import llm
    windows = list(windows or [])
    lo, hi = clip_duration_bounds()
    groups, bands, low, high = detail_plan(windows)
    cuts = []
    if model:
        for group, (glow, ghigh) in zip(groups, bands):
            listing = '\n'.join('[%s %.1f-%.1f] %s' % (
                w.get('id'), w.get('start', 0), w.get('end', 0),
                (w.get('text') or '')[:1500]) for w in group)
            try:
                payload = {'model': model,
                           'prompt': _DETAIL_PROMPT.format(
                               per=per_window, total=ghigh, windows=listing),
                           'stream': False, 'format': 'json',
                           'options': {'temperature': 0.2, 'num_predict': 900}}
                data = llm.parse_json(llm.complete(model, payload))
                rows = data.get('clips') if isinstance(data, dict) else None
                if not isinstance(rows, list):
                    raise ValueError('no clips list')
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    try:
                        s, e = float(row.get('start')), float(row.get('end'))
                        value = float(row.get('predicted_score'))
                    except (TypeError, ValueError):
                        continue
                    if not (0 <= s < e <= float(duration) and 0 <= value <= 100):
                        continue
                    if e - s < lo * 0.5 or e - s > hi * 1.5:
                        continue    # gross violation of the 15-60 s band: drop,
                                    # don't let snapping repair garbage into a clip
                    snapped = snap_to_words(s, e, words, duration, lo, hi)
                    if snapped[1] - snapped[0] < lo:
                        continue
                    if _words_in(words, snapped[0], snapped[1]) < 8:
                        continue    # a cut must contain real speech
                    cuts.append({'window': row.get('window'),
                                 'start': snapped[0], 'end': snapped[1],
                                 'predicted_score': round(value, 1),
                                 'hook': str(row.get('hook') or '')[:80],
                                 'title': str(row.get('title') or '')[:70]})
            except Exception:
                for w in group:      # one bad group call cannot lose the window
                    cut = _local_detail(w, words, duration, lo, hi)
                    if cut:
                        cuts.append(cut)
    else:
        for w in windows:
            cut = _local_detail(w, words, duration, lo, hi)
            if cut:
                cuts.append(cut)
    cuts = dedupe_overlapping(cuts)
    cuts.sort(key=lambda c: -_score(c))
    return cuts


# --- Whole selection ---------------------------------------------------------

def select_moments(words, duration, count, model=None, audio=None):
    """The whole two-pass selection in one call.

    Returns up to ``count`` cuts (best first), each a dict with ``start``,
    ``end``, ``predicted_score`` (0-100), ``hook``, ``title`` and
    ``window``. The floor is enforced in code: when the detail pass comes
    back under the floor, the next-best windows are tried for the
    difference. Empty stays empty — no padding with filler.
    """
    segments = segments_from_words(words)
    windows = build_windows(segments, duration)
    if not windows:
        return []
    if model:
        scored = score_windows_llm(model, windows)
    else:
        scored = {wid: (value, 'local')
                  for wid, value in score_windows_local(windows, audio).items()}
    ranked = sorted(windows,
                    key=lambda w: -scored.get(w.get('id'), (0, ''))[0])
    target = shortlist_target(duration)
    shortlist = ranked[:target]
    cuts = plan_cuts(shortlist, words, duration, model)
    _, _, low, high = detail_plan(shortlist)
    need = max(low, min(count, high)) if count else low
    if len(cuts) < need:                     # floor: try the next-best windows
        rest = [w for w in ranked[target:] if w not in shortlist]
        extra = plan_cuts(rest, words, duration, model)
        cuts = dedupe_overlapping(cuts + extra)
        cuts.sort(key=lambda c: -_score(c))
    return trim_to_best(cuts, max(count, 1)) if count else cuts
