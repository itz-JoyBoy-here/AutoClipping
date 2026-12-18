"""Ready-to-post package for a finished clip: high-CTR title, description,
hook, tags and thumbnail text — everything needed to publish the clip.

The title is decided from the WHOLE video, not the clip alone: one
video_brief() call per job reads the full transcript (topic, arc,
standout moments, people and numbers) and every clip's package is
written against that brief. But the brief is CONTEXT ONLY — it tells
the model why this clip matters, so it picks the right angle among the
clip's own lines. Every word of the title, hook and description must
come from the clip's own transcript: the viewer watches THIS clip, so
the title must be what THIS clip delivers. A title naming something
from another part of the video is dropped, however high its CTR score.

Backend order: (1) Muse cloud through llm.py when it is configured (Meta
Model API, model muse-spark-1.3 — the 'muse' preset in llm.PRESETS); (2) a
local Ollama model; (3) a rule-based draft built from the transcript,
clearly labelled ``source: 'draft'`` — never presented as AI output.

Grounding is the whole point. A title that the clip does not deliver is
worse than a plain one: it earns the click and loses the viewer. So every
AI answer is validated the same way smart.py validates a judge answer —
the hook must be supported by the transcript, and any number in the title
or hook must actually occur in the transcript. A candidate that fails a
check is dropped, never repaired into the winner; if none survives, a
real line from the clip is used instead.
"""
import json
import re
from pathlib import Path

import curation
import llm
import store
from moments import _STOPWORDS

PACKAGE_PROMPT = (
    'You write YouTube Shorts / Reels metadata for ONE clip from a longer '
    'video. The WHOLE VIDEO is: topic "{topic}"; arc: {arc}; its standout '
    'moments: {standout}; people and numbers that matter: {entities}. '
    'Use that ONLY to understand what the video is about and why this clip '
    'matters. Every word in the title, hook and description must come from '
    'the clip transcript below — the viewer will watch THIS clip, so the '
    'title must be what THIS clip delivers, never something from another '
    'part of the video.\n'
    'THIS clip is {clip_role}: {t}\n'
    'Everything you write must be true to the clip transcript — never invent '
    'events, numbers, money, people or accusations. The title must make a '
    'stranger stop scrolling: a curiosity gap, a bold claim from what was '
    'actually said, or a before/after contrast. Write THREE different '
    'titles, 5-12 words each, at most 100 characters, no clickbait the clip '
    'does not deliver, no ALL-CAPS shouting, no "watch this". The best one '
    'names the specific thing that happens IN THIS CLIP — its hook line or '
    'its payoff. The description is 2 sentences: what happens in THIS clip '
    'plus its payoff, both from the clip transcript, in the clip language, '
    'no links, no @handles, no "subscribe". The hook is the on-screen opening line: '
    'write THREE, 5-9 words each, real lines from the clip. Tags are 6-8 '
    'search terms people would type. Hashtags are 5-8 without #. Thumbnail '
    'text is 2-5 punchy words from the hook.\n'
    'Clip facts: duration {dur:.0f}s, kind {kind}, game {game}, '
    'viral score {score}/99.\n'
    'Reply ONLY with JSON: {{"titles": [{{"title": "...", "why": "one line"}}], '
    '"hooks": [{{"hook": "...", "why": "one line"}}], "description": "...", '
    '"tags": ["..."], "hashtags": ["..."], "thumbnail_text": "..."}}'
)

_BRIEF_PROMPT = (
    'You are planning YouTube Shorts titles for ONE long video. Read the '
    'transcript excerpts below — the video\'s best moments first, then the '
    'opening and the ending. Summarise what the video is REALLY about, in '
    'one line, and what makes it worth watching. Reply ONLY with JSON: '
    '{{"topic": "5 words max", "arc": "one sentence: setup to payoff", '
    '"standout": [{{"start": seconds, "line": "one line, what happens"}}], '
    '"entities": ["names, games, numbers that matter"]}}\n{excerpts}'
)

_LINKS = re.compile(r'(?i)(?:https?://|www\.)\S+|\b[\w-]+\.(?:com|net|org|io|gg|tv|ly|me|co|xyz|app|link|shop)\b\S*|@\w+')

_CURIOSITY = ('why', 'how', 'what', 'secret', 'nobody', 'never', 'finally',
              'wait', 'but', 'instead', 'wrong', 'mistake', 'truth', 'first',
              'last', 'stuck', 'actually')
_POWER = ('shocked', 'unbelievable', 'insane', 'impossible', 'exposed',
          'wins', 'loses', 'destroyed', 'perfect', 'real', 'hidden',
          'reveals', 'breaks')
_GENERIC = ('watch this', 'epic', 'amazing', 'must watch', 'viral',
            "you wont believe", "you won't believe", 'incredible',
            'crazy moment', 'best ever', 'omg')


def pick_model():
    """Model id for llm.complete: Muse cloud first, then Ollama, else None."""
    cloud = llm.model_name()
    if cloud:
        return cloud
    try:
        import smart
        return smart._model()
    except Exception:
        return None


def _numbers(text):
    return set(re.findall(r'\d+(?:[.,]\d+)?', str(text or '')))


def _clean_tag(tag):
    return re.sub(r'[^\w]', '', str(tag or ''))[:30]


def _keywords(text, n=8):
    """Most frequent content words in the transcript, for draft tags."""
    counts = {}
    for token in re.findall(r'\w+', str(text or '').casefold()):
        if len(token) > 2 and token not in _STOPWORDS:
            counts[token] = counts.get(token, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return [word for word, _ in ranked[:n]]


def _trim_title(title):
    title = ' '.join(str(title or '').split())
    if len(title) <= 100:
        return title
    cut = title[:100].rsplit(' ', 1)[0]
    return cut[:100].rstrip(' ,;:') if cut else title[:100]


def _mmss(seconds):
    seconds = max(0, int(float(seconds or 0)))
    if seconds >= 3600:
        return '%d:%02d:%02d' % (seconds // 3600, (seconds % 3600) // 60, seconds % 60)
    return '%d:%02d' % (seconds // 60, seconds % 60)


def ctr_score(title, transcript, allowed=None):
    """Transparent 0-100 click-through estimate for a title.

    Rewards a curiosity gap, a real number, a specific named thing, a
    power word and a 40-90 character length; penalises generic filler
    and ALL-CAPS shouting. A number in the title that never occurs in
    the transcript (or in ``allowed`` — the game's own numbers, such as
    the 6 in GTA 6) scores 0 — a lie is not a high-CTR title.
    """
    title = ' '.join(str(title or '').split())
    if not title:
        return 0
    numbers = _numbers(title)
    if not numbers.issubset(_numbers(transcript) | set(allowed or ())):
        return 0
    lower = title.casefold()
    score = 30.0
    if '?' in title or any(re.search(r'(?<!\w)' + re.escape(w) + r'(?!\w)', lower)
                           for w in _CURIOSITY):
        score += 25.0
    if numbers & _numbers(transcript):
        score += 15.0
    if re.search(r'\b[A-Z][a-z]{2,}\b', title):
        score += 10.0
    if any(re.search(r'(?<!\w)' + re.escape(w) + r'(?!\w)', lower) for w in _POWER):
        score += 10.0
    n = len(title)
    if 40 <= n <= 90:
        score += 10.0
    elif 25 <= n < 40 or 90 < n <= 100:
        score += 5.0
    if any(p in lower for p in _GENERIC):
        score -= 30.0
    if re.search(r'\b[A-Z]{3,}\b', title):
        score -= 20.0
    return round(max(0.0, min(100.0, score)), 1)


def _content_words(text):
    """Content words of a line, stemmed the way curation.hook_supported does."""
    words = set()
    for token in re.findall(r'\w+', str(text or '').casefold()):
        if token in _STOPWORDS:
            continue
        for ending in ('ing', 'ed', 'es', 's'):
            if token.endswith(ending) and len(token) > len(ending) + 3:
                token = token[:-len(ending)]
                break
        words.add(token)
    return words


def _title_supported(title, transcript, game=''):
    """A title must be the clip's own words: at least half its content
    words (and at least two) occur in the clip transcript or the game
    name. A title naming something from another part of the video — a
    person, a number, an event the clip never mentions — does not count,
    however high its CTR score."""
    proposed = _content_words(title)
    if not proposed:
        return False
    allowed = _content_words(transcript) | _content_words(game)
    shared = proposed & allowed
    return len(shared) >= 2 and len(shared) / len(proposed) >= 0.5


def video_brief(words, duration, model=None, coverage='full'):
    """One whole-video brief per job, for writing titles against.

    ``words`` is the full transcript (or the found clips' words when the
    source has no full transcript). Returns {topic, arc, standout,
    entities, coverage, duration}. With a model this is one LLM call;
    without one it is built locally from the best windows and top
    keywords — never empty, never invented.
    """
    text = ' '.join(str(w.get('text') or '') for w in (words or []))
    brief = {'topic': '', 'arc': '', 'standout': [], 'entities': [],
             'coverage': coverage, 'duration': round(float(duration or 0), 1)}
    if not text.strip():
        return brief
    excerpts = []
    try:
        from moments import segments_from_words, build_windows, score_windows_local
        segs = segments_from_words(words)
        wins = build_windows(segs, duration or 0)
        scored = score_windows_local(wins)
        ranked = sorted(wins, key=lambda w: -scored.get(w.get('id'), 0))
        for w in ranked[:5]:
            excerpts.append('[%s-%s] %s' % (_mmss(w.get('start', 0)), _mmss(w.get('end', 0)),
                                            (w.get('text') or '')[:700]))
        brief['standout'] = [{'start': round(float(w.get('start') or 0), 1),
                              'line': (w.get('text') or '').strip().split('.')[0][:120]}
                             for w in ranked[:5] if (w.get('text') or '').strip()]
        opening = ' '.join(str(x.get('text') or '') for x in (words or [])
                           if float(x.get('start') or 0) < 60)
        if opening:
            excerpts.append('[opening] ' + opening[:800])
        if duration and duration > 60:
            ending = ' '.join(str(x.get('text') or '') for x in (words or [])
                              if float(x.get('start') or 0) > duration - 60)
            if ending:
                excerpts.append('[ending] ' + ending[:800])
        brief['entities'] = _keywords(text, 8)
        brief['topic'] = ' '.join(brief['entities'][:5])
    except Exception:
        excerpts = [text[:4000]]
    if model:
        prompt = _BRIEF_PROMPT.format(excerpts='\n'.join(excerpts)[:5000])
        try:
            payload = {'model': model, 'prompt': prompt,
                       'stream': False, 'format': 'json',
                       'options': {'temperature': 0.2, 'num_predict': 400}}
            out = llm.parse_json(llm.complete(model, payload))
            if isinstance(out, dict):
                if str(out.get('topic') or '').strip():
                    brief['topic'] = str(out['topic'])[:80]
                if str(out.get('arc') or '').strip():
                    brief['arc'] = str(out['arc'])[:240]
                rows = out.get('standout') if isinstance(out.get('standout'), list) else []
                parsed = []
                for row in rows[:5]:
                    if isinstance(row, dict) and str(row.get('line') or '').strip():
                        try:
                            start = float(row.get('start') or 0)
                        except (TypeError, ValueError):
                            start = 0.0
                        parsed.append({'start': round(start, 1),
                                       'line': str(row['line'])[:140]})
                if parsed:
                    brief['standout'] = parsed
                ents = [str(e)[:40] for e in
                        (out.get('entities') if isinstance(out.get('entities'), list) else [])
                        if str(e).strip()][:8]
                if ents:
                    brief['entities'] = ents
        except Exception:
            pass
    return brief


def _clip_role(clip, brief):
    """Where this clip sits in the whole video, for the title prompt."""
    start = float(clip.get('start') or 0)
    for s in (brief or {}).get('standout') or []:
        if abs(float(s.get('start') or 0) - start) <= 90:
            return 'the standout moment at %s' % _mmss(start)
    duration = float((brief or {}).get('duration') or 0)
    if duration and start < 0.1 * duration:
        return 'an early moment in the video'
    if duration and start > 0.8 * duration:
        return 'the closing moment of the video'
    return 'a moment from the middle of the video'


def _draft(clip, transcript, brief=None):
    """Rule-based package from the transcript. Labelled draft, never AI."""
    hook = curation.extract_hook(transcript) if transcript else 'Clip'
    title = str(clip.get('title') or '').strip()
    if (not title or len(title.split()) < 3 or
            not _title_supported(title, transcript, clip.get('game') or '')):
        sentences = [s.strip() for s in re.split(r'[.!?।\n]+', transcript)
                     if len(s.split()) >= 4]
        title = ' '.join((sentences[0].split()[:9] if sentences else
                          transcript.split()[:9]))
    title = _trim_title(title) or 'Clip'
    sentences = [s.strip() for s in re.split(r'[.!?।\n]+', transcript)
                 if len(s.split()) >= 4]
    description = '. '.join(sentences[:2])[:300]
    if description and not description.endswith('.'):
        description += '.'
    game = str(clip.get('game') or '').strip()
    allowed = _numbers(transcript) | _numbers(game)
    tags = []
    if game:
        tags.append(_clean_tag(game))
    for word in _keywords(transcript, 8):
        if word not in tags:
            tags.append(word)
    tags = [t for t in tags if t][:8]
    return {
        'title': title,
        'description': description,
        'hook': hook[:80],
        'tags': tags,
        'hashtags': tags[:8],
        'thumbnail_text': ' '.join(hook.split()[:5]),
        'title_options': [{'title': title, 'ctr': ctr_score(title, transcript, allowed),
                           'why': 'transcript draft'}],
        'hook_options': [{'hook': hook[:80], 'ctr': ctr_score(hook, transcript, allowed),
                          'why': 'transcript draft'}],
        'ctr_score': ctr_score(title, transcript, allowed),
        'source': 'draft',
        'model': None,
        'ai': False,
        'note': 'Draft from the transcript — connect Muse or Ollama for AI titles.',
    }


def _validate(out, clip, transcript, checks, brief=None):
    """Ground an AI answer in the clip and pick the best title and hook.

    Every candidate title/hook is checked (numbers must occur in the
    transcript; a hook must be supported by it). The survivors are ranked
    by ctr_score and the best wins; all survivors stay in the package as
    title_options / hook_options. A candidate that fails a check is
    dropped, never repaired into the winner.
    """
    titles = []
    allowed = _numbers(transcript) | _numbers(clip.get('game') or '')
    rows = out.get('titles') if isinstance(out.get('titles'), list) else []
    for row in rows:
        text = _trim_title(row.get('title') if isinstance(row, dict) else row)
        if len(text) < 5:
            continue
        if not _numbers(text).issubset(allowed):
            checks.append('dropped a title with a number the clip never says')
            continue
        if not _title_supported(text, transcript, clip.get('game') or ''):
            checks.append('dropped a title whose words are not in the clip')
            continue
        titles.append({'title': text, 'ctr': ctr_score(text, transcript, allowed),
                       'why': str(row.get('why') or '')[:120] if isinstance(row, dict) else ''})
    if not titles and out.get('title'):      # a model returning one title still works
        text = _trim_title(out.get('title'))
        if (len(text) >= 5 and _numbers(text).issubset(allowed) and
                _title_supported(text, transcript, clip.get('game') or '')):
            titles.append({'title': text, 'ctr': ctr_score(text, transcript, allowed), 'why': ''})
    hooks = []
    rows = out.get('hooks') if isinstance(out.get('hooks'), list) else []
    for row in rows:
        text = str(row.get('hook') if isinstance(row, dict) else row or '').strip()[:80]
        if (not text or not curation.hook_supported(text, transcript) or
                not _numbers(text).issubset(allowed)):
            continue
        hooks.append({'hook': text, 'ctr': ctr_score(text, transcript, allowed),
                      'why': str(row.get('why') or '')[:120] if isinstance(row, dict) else ''})
    if not hooks and out.get('hook'):
        text = str(out.get('hook') or '').strip()[:80]
        if text and curation.hook_supported(text, transcript) and _numbers(text).issubset(allowed):
            hooks.append({'hook': text, 'ctr': ctr_score(text, transcript, allowed), 'why': ''})
    titles.sort(key=lambda r: -r['ctr'])
    hooks.sort(key=lambda r: -r['ctr'])
    fallback = _draft(clip, transcript, brief)
    title = titles[0]['title'] if titles else fallback['title']
    hook = hooks[0]['hook'] if hooks else fallback['hook']
    if not titles:
        checks.append('no title survived grounding, used a line from the clip')
    if not hooks:
        checks.append('no hook survived grounding, used a real line')
    description = re.sub(r'\s{2,}', ' ', _LINKS.sub(
        '', re.sub(r'[\x00-\x1f\x7f]+', ' ', str(out.get('description') or '')))).strip()[:300]
    if description and not _numbers(description).issubset(allowed):
        checks.append('description had a number the clip never says, used the clip lines instead')
        description = fallback['description']
    tags = []
    for raw in (out.get('tags') if isinstance(out.get('tags'), list) else [])[:10]:
        tag = _clean_tag(raw)
        if tag and tag.lower() not in {t.lower() for t in tags}:
            tags.append(tag)
    hashtags = []
    for raw in (out.get('hashtags') if isinstance(out.get('hashtags'), list) else [])[:10]:
        tag = _clean_tag(raw)
        if tag and tag.lower() not in {t.lower() for t in hashtags}:
            hashtags.append(tag)
    if len(tags) < 3:                       # too thin to post with: top up from the clip
        for word in _keywords(transcript, 8):
            if word not in tags:
                tags.append(word)
            if len(tags) >= 6:
                break
        checks.append('tags topped up from the transcript')
    if not hashtags:
        hashtags = tags[:8]
    thumb = str(out.get('thumbnail_text') or '').strip()
    if not thumb or len(thumb.split()) > 6:
        thumb = ' '.join(hook.split()[:5])
    return {
        'title': title,
        'description': description,
        'hook': hook,
        'tags': tags[:8],
        'hashtags': hashtags[:8],
        'thumbnail_text': thumb[:60],
        'title_options': titles[:3] or fallback['title_options'],
        'hook_options': hooks[:3] or fallback['hook_options'],
        'ctr_score': titles[0]['ctr'] if titles else fallback['ctr_score'],
    }


def build_package(clip, model=None, game=None, brief=None):
    """Build the ready-to-post package for one finished clip.

    ``clip`` carries ``transcript`` (or ``words``), ``start``/``end``,
    ``score``, ``kind``, and any fields smart.py already wrote (title,
    hook, description, hashtags). ``model`` overrides the picked model;
    pass ``model=False`` to force the draft. ``brief`` is the whole-video
    brief from video_brief() — without it the title is written from the
    clip alone. Returns a dict with the package plus ``source``, ``ai``
    and ``checks``.
    """
    transcript = str(clip.get('transcript') or '').strip()
    if not transcript and clip.get('words'):
        transcript = ' '.join(str(w.get('text') or '')
                              for w in clip.get('words') or []).strip()
    duration = float(clip.get('end', 0) or 0) - float(clip.get('start', 0) or 0)
    base = {
        'viral_score': min(99, int(clip.get('score') or clip.get('viral') or 0)),
        'kind': clip.get('kind') or 'other',
        'start': round(float(clip.get('start', 0) or 0), 2),
        'end': round(float(clip.get('end', 0) or 0), 2),
        'duration': round(duration, 2),
        'game': game or clip.get('game') or '',
        'brief_topic': str((brief or {}).get('topic') or ''),
    }
    if model is False or not transcript:
        fields = _draft(clip, transcript, brief)
        return {**base, **fields, 'checks': ['no transcript' if not transcript else 'draft requested']}
    if model is None:
        model = pick_model()
    if not model:
        fields = _draft(clip, transcript, brief)
        return {**base, **fields, 'checks': ['no AI model available, draft from transcript']}
    checks = []
    standout = ', '.join('%s (%s)' % (s.get('line', ''), _mmss(s.get('start', 0)))
                         for s in (brief or {}).get('standout') or []) or 'unknown'
    prompt = PACKAGE_PROMPT.format(
        topic=(brief or {}).get('topic') or 'unknown',
        arc=(brief or {}).get('arc') or 'unknown',
        standout=standout,
        entities=', '.join((brief or {}).get('entities') or []) or 'unknown',
        clip_role=_clip_role(clip, brief),
        t=transcript[:3000], dur=duration, kind=base['kind'],
        game=base['game'] or 'unknown', score=base['viral_score'])
    try:
        payload = {'model': model, 'prompt': prompt, 'stream': False,
                   'format': 'json',
                   'options': {'temperature': 0.4, 'num_predict': 700}}
        out = llm.parse_json(llm.complete(model, payload))
        if not isinstance(out, dict):
            raise ValueError('model did not return JSON')
        fields = _validate(out, clip, transcript, checks, brief)
    except Exception as exc:               # noqa: BLE001 - a failed AI call must not lose the clip
        checks.append('AI package failed (%s), used the transcript draft' % type(exc).__name__)
        fields = _draft(clip, transcript, brief)
        return {**base, **fields, 'checks': checks}
    source = 'muse' if model == 'cloud:muse-spark-1.3' else (
        'cloud' if str(model).startswith('cloud:') else 'ollama')
    return {**base, **fields, 'source': source, 'model': str(model),
            'ai': True, 'checks': checks}


def package_text(package):
    """Human-readable copy-paste block for the post."""
    lines = [
        'TITLE: ' + package.get('title', ''),
        'CTR: ' + str(package.get('ctr_score', '')) + '/100',
        '',
        'HOOK (first 3 seconds): ' + package.get('hook', ''),
        '',
        'DESCRIPTION: ' + package.get('description', ''),
        '',
        'TAGS: ' + ', '.join(package.get('tags') or []),
        'HASHTAGS: ' + ' '.join('#' + t for t in package.get('hashtags') or []),
        'THUMBNAIL TEXT: ' + package.get('thumbnail_text', ''),
    ]
    alternates = [o.get('title') for o in (package.get('title_options') or [])[1:]
                  if o.get('title') and o.get('title') != package.get('title')]
    if alternates:
        lines += ['', 'ALTERNATE TITLES: ' + ' | '.join(alternates)]
    lines += [
        '',
        'Source: %s · viral %s/99' % (package.get('source'),
                                       package.get('viral_score')),
    ]
    return '\n'.join(lines)


def save_package(data_dir, clip_id, package):
    """Write ``<clip_id>.package.json`` next to the clip record."""
    path = store.records(data_dir) / (str(clip_id) + '.package.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({**package, 'text': package_text(package)},
                               ensure_ascii=False, indent=2), encoding='utf-8')
    return str(path)
