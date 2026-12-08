"""Ready-to-post package for a finished clip: high-CTR title, description,
hook, tags and thumbnail text — everything needed to publish the clip.

Backend order: (1) Muse cloud through llm.py when it is configured (Meta
Model API, model muse-spark-1.3 — the 'muse' preset in llm.PRESETS); (2) a
local Ollama model; (3) a rule-based draft built from the transcript,
clearly labelled ``source: 'draft'`` — never presented as AI output.

Grounding is the whole point. A title that the clip does not deliver is
worse than a plain one: it earns the click and loses the viewer. So every
AI answer is validated the same way smart.py validates a judge answer —
the hook must be supported by the transcript, and any number in the title
or hook must actually occur in the transcript. Anything that fails a check
falls back to a real line from the clip (curation.extract_hook), never to
an invented one.
"""
import json
import re
from pathlib import Path

import curation
import llm
from moments import _STOPWORDS

PACKAGE_PROMPT = (
    'You write YouTube Shorts / Reels metadata for ONE clip. Everything you '
    'write must be true to the transcript below — never invent events, '
    'numbers, money, people or accusations. The title must make a stranger '
    'stop scrolling: a curiosity gap, a bold claim from what was actually '
    'said, or a before/after contrast. 5-12 words, at most 100 characters, '
    'no clickbait the clip does not deliver, no ALL-CAPS shouting, no '
    '"watch this". The description is 2 sentences: what happens plus why it '
    'matters, in the clip language, no links, no @handles, no "subscribe". '
    'The hook is the on-screen opening line, 5-9 words, a real line from '
    'the clip. Tags are 6-8 search terms people would type. Hashtags are '
    '5-8 without #. Thumbnail text is 2-5 punchy words from the hook.\n'
    'Transcript:\n"""{t}"""\n'
    'Clip facts: duration {dur:.0f}s, kind {kind}, game {game}, '
    'viral score {score}/99.\n'
    'Reply ONLY with JSON: {{"title": "...", "description": "...", '
    '"hook": "...", "tags": ["..."], "hashtags": ["..."], '
    '"thumbnail_text": "..."}}'
)

_LINKS = re.compile(r'(?i)(?:https?://|www\.)\S+|\b[\w-]+\.(?:com|net|org|io|gg|tv|ly|me|co|xyz|app|link|shop)\b\S*|@\w+')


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


def _draft(clip, transcript):
    """Rule-based package from the transcript. Labelled draft, never AI."""
    hook = curation.extract_hook(transcript) if transcript else 'Clip'
    title = str(clip.get('title') or '').strip()
    if not title or len(title.split()) < 3:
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
        'source': 'draft',
        'model': None,
        'ai': False,
        'note': 'Draft from the transcript — connect Muse or Ollama for AI titles.',
    }


def _validate(out, clip, transcript, checks):
    """Ground an AI answer in the clip. Returns the package fields."""
    title = _trim_title(out.get('title'))
    if len(title) < 5:
        checks.append('title too short, replaced with a line from the clip')
        title = _trim_title(_draft(clip, transcript)['title'])
    if not _numbers(title).issubset(_numbers(transcript)):
        checks.append('title had a number the clip never says, replaced')
        title = _trim_title(_draft(clip, transcript)['title'])
    hook = str(out.get('hook') or '').strip()[:80]
    if (not hook or not curation.hook_supported(hook, transcript) or
            not _numbers(hook).issubset(_numbers(transcript))):
        checks.append('hook not supported by the transcript, replaced with a real line')
        hook = curation.extract_hook(transcript)
    description = re.sub(r'\s{2,}', ' ', _LINKS.sub(
        '', re.sub(r'[\x00-\x1f\x7f]+', ' ', str(out.get('description') or '')))).strip()[:300]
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
    }


def build_package(clip, model=None, game=None):
    """Build the ready-to-post package for one finished clip.

    ``clip`` carries ``transcript`` (or ``words``), ``start``/``end``,
    ``score``, ``kind``, and any fields smart.py already wrote (title,
    hook, description, hashtags). ``model`` overrides the picked model;
    pass ``model=False`` to force the draft. Returns a dict with the
    package plus ``source``, ``ai`` and ``checks``.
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
    }
    if model is False or not transcript:
        fields = _draft(clip, transcript)
        return {**base, **fields, 'checks': ['no transcript' if not transcript else 'draft requested']}
    if model is None:
        model = pick_model()
    if not model:
        fields = _draft(clip, transcript)
        return {**base, **fields, 'checks': ['no AI model available, draft from transcript']}
    checks = []
    try:
        prompt = PACKAGE_PROMPT.format(
            t=transcript[:3000], dur=duration, kind=base['kind'],
            game=base['game'] or 'unknown', score=base['viral_score'])
        payload = {'model': model, 'prompt': prompt, 'stream': False,
                   'format': 'json',
                   'options': {'temperature': 0.3, 'num_predict': 500}}
        out = llm.parse_json(llm.complete(model, payload))
        if not isinstance(out, dict):
            raise ValueError('model did not return JSON')
        fields = _validate(out, clip, transcript, checks)
    except Exception as exc:               # noqa: BLE001 - a failed AI call must not lose the clip
        checks.append('AI package failed (%s), used the transcript draft' % type(exc).__name__)
        fields = _draft(clip, transcript)
        return {**base, **fields, 'checks': checks}
    source = 'muse' if model == 'cloud:muse-spark-1.3' else (
        'cloud' if str(model).startswith('cloud:') else 'ollama')
    return {**base, **fields, 'source': source, 'model': str(model),
            'ai': True, 'checks': checks}


def package_text(package):
    """Human-readable copy-paste block for the post."""
    lines = [
        'TITLE: ' + package.get('title', ''),
        '',
        'HOOK (first 3 seconds): ' + package.get('hook', ''),
        '',
        'DESCRIPTION: ' + package.get('description', ''),
        '',
        'TAGS: ' + ', '.join(package.get('tags') or []),
        'HASHTAGS: ' + ' '.join('#' + t for t in package.get('hashtags') or []),
        'THUMBNAIL TEXT: ' + package.get('thumbnail_text', ''),
        '',
        'Source: %s · viral %s/99' % (package.get('source'),
                                       package.get('viral_score')),
    ]
    return '\n'.join(lines)


def save_package(data_dir, clip_id, package):
    """Write ``<clip_id>.package.json`` next to the clip record."""
    path = Path(data_dir) / (str(clip_id) + '.package.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({**package, 'text': package_text(package)},
                               ensure_ascii=False, indent=2), encoding='utf-8')
    return str(path)
