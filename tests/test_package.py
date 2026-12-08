"""Tests for package.py — the ready-to-post AI package.

The LLM paths use a stubbed llm.complete, so no model, key or network
is needed. Grounding rules are tested directly: invented numbers and
unsupported hooks must never reach the package.
"""
import json
import os
import re
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import llm
import package

TRANSCRIPT = (
    "Speed wins on time with 422 thousand in the bank. Wait, why did the "
    "keys end up in his pocket?! Nobody tells you this about the old car. "
    "He finally found the mistake after three hours of searching."
)


def clip(**over):
    base = {'transcript': TRANSCRIPT, 'start': 10.0, 'end': 55.0,
            'score': 82, 'kind': 'story', 'game': 'GTA 6'}
    base.update(over)
    return base


GOOD = {
    'titles': [
        {'title': 'Speed Wins On Time In GTA 6', 'why': 'plain result'},
        {'title': 'He Won On Time With 422 Thousand In The Bank', 'why': 'real number'},
        {'title': 'Why Did The Keys End Up In His Pocket?!', 'why': 'curiosity gap'},
    ],
    'hooks': [
        {'hook': 'The keys were in his pocket', 'why': 'plain line'},
        {'hook': 'He finally found the mistake', 'why': 'payoff line'},
        {'hook': 'Why did the keys end up in his pocket after 422 thousand?!', 'why': 'question plus number'},
    ],
    'description': 'Speed takes the win as the timer ends. The keys were in his pocket the whole time.',
    'tags': ['gta 6', 'speed', 'keys', 'pocket', 'win', 'timer'],
    'hashtags': ['gta6', 'speed', 'gaming', 'shorts'],
    'thumbnail_text': 'KEYS IN HIS POCKET?!',
}

BRIEF = {'topic': 'GTA 6 race for 422 thousand',
         'arc': 'Speed and Kai race to a million, the timer decides it.',
         'standout': [{'start': 10.0, 'line': 'Speed wins on time with 422 thousand'}],
         'entities': ['speed', 'kai', 'gta 6', '422'],
         'coverage': 'full', 'duration': 600.0}


def make_words(text, start=0.0, wps=2.5):
    out, t = [], float(start)
    for token in text.split():
        out.append({'start': round(t, 3), 'end': round(t + 0.35, 3), 'text': token})
        t += 1.0 / wps
    return out


class TestDraft(unittest.TestCase):
    def test_draft_is_labelled_not_ai(self):
        pkg = package.build_package(clip(), model=False)
        self.assertEqual(pkg['source'], 'draft')
        self.assertFalse(pkg['ai'])
        self.assertIn('Draft', pkg['note'])
        self.assertLessEqual(len(pkg['title']), 100)
        self.assertTrue(pkg['tags'])
        self.assertTrue(pkg['hook'])

    def test_draft_hook_is_a_real_line(self):
        pkg = package.build_package(clip(), model=False)
        self.assertIn(pkg['hook'][:20].lower(), TRANSCRIPT.lower())

    def test_empty_transcript(self):
        pkg = package.build_package(clip(transcript=''), model=False)
        self.assertEqual(pkg['source'], 'draft')
        self.assertIn('no transcript', ' '.join(pkg['checks']))


class TestCTR(unittest.TestCase):
    def test_question_number_and_power_beat_plain(self):
        strong = package.ctr_score(
            'Why did the keys end up in his pocket after 422 thousand?!', TRANSCRIPT)
        plain = package.ctr_score('Speed Wins On Time In GTA 6', TRANSCRIPT)
        self.assertGreater(strong, plain)
        self.assertGreaterEqual(strong, 85)

    def test_invented_number_scores_zero(self):
        self.assertEqual(
            package.ctr_score('He Won $1,000,000 In One Night', TRANSCRIPT), 0)

    def test_generic_phrase_penalised(self):
        generic = package.ctr_score('Watch this epic moment now', TRANSCRIPT)
        plain = package.ctr_score('Speed Wins On Time In GTA 6', TRANSCRIPT, {'6'})
        self.assertLess(generic, plain)


class TestBrief(unittest.TestCase):
    def _words(self):
        return make_words((TRANSCRIPT + ' ') * 20, 0.0, wps=2.5)

    def test_local_brief_from_words(self):
        words = self._words()
        brief = package.video_brief(words, 300.0, model=None)
        self.assertTrue(brief['topic'])
        self.assertTrue(brief['standout'])
        self.assertTrue(brief['entities'])
        self.assertEqual(brief['coverage'], 'full')
        self.assertEqual(brief['duration'], 300.0)

    def test_llm_brief(self):
        answer = {'topic': 'GTA 6 race for 422 thousand',
                  'arc': 'Speed and Kai race to a million, the timer decides it.',
                  'standout': [{'start': 120.5, 'line': 'Speed wins on time'}],
                  'entities': ['speed', 'kai', 'gta 6', '422']}
        with mock.patch('llm.complete', return_value=json.dumps(answer)):
            brief = package.video_brief(self._words(), 300.0, model='fake-model')
        self.assertEqual(brief['topic'], answer['topic'])
        self.assertEqual(brief['arc'], answer['arc'])
        self.assertEqual(brief['standout'][0]['line'], 'Speed wins on time')
        self.assertEqual(brief['entities'], answer['entities'])

    def test_empty_words(self):
        brief = package.video_brief([], 0)
        self.assertEqual(brief['topic'], '')
        self.assertEqual(brief['standout'], [])


class TestLLM(unittest.TestCase):
    def test_good_answer_kept(self):
        with mock.patch('llm.complete', return_value=json.dumps(GOOD)):
            pkg = package.build_package(clip(), model='fake-model')
        self.assertTrue(pkg['ai'])
        self.assertEqual(pkg['source'], 'ollama')
        # The best title wins, not the first: the curiosity-gap title (CTR 70)
        # beats the plain result (55) and the number title (65).
        self.assertEqual(pkg['title'], 'Why Did The Keys End Up In His Pocket?!')
        self.assertEqual(pkg['ctr_score'], 70)
        self.assertEqual(pkg['hook'], 'Why did the keys end up in his pocket after 422 thousand?!')
        self.assertEqual(len(pkg['title_options']), 3)
        self.assertEqual(len(pkg['hook_options']), 3)
        self.assertEqual(pkg['checks'], [])

    def test_brief_reaches_the_model(self):
        seen = {}

        def fake_complete(model, payload):
            seen['prompt'] = payload.get('prompt', '')
            return json.dumps(GOOD)

        with mock.patch('llm.complete', side_effect=fake_complete):
            pkg = package.build_package(clip(), model='fake-model', brief=BRIEF)
        self.assertEqual(pkg['brief_topic'], BRIEF['topic'])
        self.assertIn(BRIEF['topic'], seen['prompt'])
        self.assertIn('standout moment at 0:10', seen['prompt'])

    def test_muse_source(self):
        with mock.patch('llm.complete', return_value=json.dumps(GOOD)):
            pkg = package.build_package(clip(), model='cloud:muse-spark-1.3')
        self.assertEqual(pkg['source'], 'muse')

    def test_invented_number_in_title_rejected(self):
        bad = dict(GOOD, titles=[{'title': 'He Won $1,000,000 In One Night', 'why': ''}] + GOOD['titles'])
        with mock.patch('llm.complete', return_value=json.dumps(bad)):
            pkg = package.build_package(clip(), model='fake-model')
        self.assertNotIn('1,000,000', pkg['title'])
        self.assertNotIn('1,000,000', ' | '.join(o['title'] for o in pkg['title_options']))
        self.assertTrue(any('number' in c for c in pkg['checks']))

    def test_unsupported_hook_replaced(self):
        bad = dict(GOOD, hooks=[{'hook': 'Epic moment watch this now', 'why': ''}])
        with mock.patch('llm.complete', return_value=json.dumps(bad)):
            pkg = package.build_package(clip(), model='fake-model')
        self.assertNotEqual(pkg['hook'], 'Epic moment watch this now')
        self.assertIn(pkg['hook'][:20].lower(), TRANSCRIPT.lower())
        self.assertTrue(any('hook' in c for c in pkg['checks']))

    def test_title_words_must_come_from_the_clip(self):
        # A title naming something from another part of the video is
        # dropped, however clickable it sounds — the title must be what
        # THIS clip delivers.
        bad = dict(GOOD, titles=[{'title': 'Kai Loses The Million Dollar Race', 'why': 'drama'}] + GOOD['titles'])
        with mock.patch('llm.complete', return_value=json.dumps(bad)):
            pkg = package.build_package(clip(), model='fake-model')
        self.assertNotIn('Kai Loses', ' | '.join(o['title'] for o in pkg['title_options']))
        self.assertTrue(any('words are not in the clip' in c for c in pkg['checks']))
        self.assertEqual(pkg['title'], 'Why Did The Keys End Up In His Pocket?!')

    def test_title_supported(self):
        self.assertTrue(package._title_supported(
            'Speed Wins On Time In GTA 6', TRANSCRIPT, 'GTA 6'))
        self.assertTrue(package._title_supported(
            'Why Did The Keys End Up In His Pocket?!', TRANSCRIPT, 'GTA 6'))
        self.assertFalse(package._title_supported(
            'Kai Loses The Million Dollar Race', TRANSCRIPT, 'GTA 6'))

    def test_description_number_must_come_from_the_clip(self):
        bad = dict(GOOD, description='Kai lost $1,000,000 in the final race. Speed cried.')
        with mock.patch('llm.complete', return_value=json.dumps(bad)):
            pkg = package.build_package(clip(), model='fake-model')
        self.assertNotIn('1,000,000', pkg['description'])
        self.assertTrue(pkg['description'].startswith('Speed wins on time'))
        self.assertTrue(any('description had a number' in c for c in pkg['checks']))

    def test_long_title_trimmed(self):
        bad = dict(GOOD, titles=[{'title': 'Speed wins on time with 422 thousand in the bank ' * 3, 'why': ''}])
        with mock.patch('llm.complete', return_value=json.dumps(bad)):
            pkg = package.build_package(clip(), model='fake-model')
        self.assertLessEqual(len(pkg['title']), 100)
        self.assertTrue(pkg['title'].startswith('Speed wins on time'))

    def test_thin_tags_topped_up(self):
        bad = dict(GOOD, tags=['gta'])
        with mock.patch('llm.complete', return_value=json.dumps(bad)):
            pkg = package.build_package(clip(), model='fake-model')
        self.assertGreaterEqual(len(pkg['tags']), 6)

    def test_llm_failure_falls_back_to_draft(self):
        with mock.patch('llm.complete', side_effect=RuntimeError('boom')):
            pkg = package.build_package(clip(), model='fake-model')
        self.assertFalse(pkg['ai'])
        self.assertEqual(pkg['source'], 'draft')
        self.assertTrue(any('failed' in c for c in pkg['checks']))

    def test_non_json_answer_falls_back(self):
        with mock.patch('llm.complete', return_value='not json at all'):
            pkg = package.build_package(clip(), model='fake-model')
        self.assertFalse(pkg['ai'])

    def test_draft_has_options(self):
        pkg = package.build_package(clip(), model=False)
        self.assertEqual(len(pkg['title_options']), 1)
        self.assertEqual(len(pkg['hook_options']), 1)
        self.assertEqual(pkg['title_options'][0]['title'], pkg['title'])


class TestPresetAndSave(unittest.TestCase):
    def test_muse_preset(self):
        preset = llm.PRESETS['muse']
        self.assertEqual(preset['base_url'], 'https://api.meta.ai/v1')
        self.assertEqual(preset['model'], 'muse-spark-1.3')

    def test_save_package(self):
        pkg = package.build_package(clip(), model=False)
        with tempfile.TemporaryDirectory() as d:
            path = package.save_package(d, 'abc123', pkg)
            saved = json.loads(open(path, encoding='utf-8').read())
        self.assertEqual(saved['title'], pkg['title'])
        self.assertIn('TITLE:', saved['text'])
        self.assertIn('HASHTAGS:', saved['text'])


class TestAppWiring(unittest.TestCase):
    def test_packaging_block_never_shadows_the_duration_helper(self):
        # Regression: the pre-render packaging block once used the name
        # `_dur` for the video duration. `_dur()` is the module function
        # that probes a file's duration (called earlier in the same job),
        # so assigning `_dur` made it a local of the whole job function
        # and the job died with "cannot access local variable '_dur'"
        # before any moment was found. The block must use its own name.
        src = open(os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), 'app.py'), encoding='utf-8').read()
        self.assertEqual(len(re.findall(r'^def _dur\(', src, re.M)), 1)
        # No assignment to the bare name `_dur` anywhere (`_brief_dur`
        # is fine — the regex needs the word boundary before it).
        self.assertEqual(len(re.findall(r'(?<![A-Za-z0-9_])_dur\s*=', src)), 0)
        self.assertIn('video_brief', src)
        self.assertIn('Writing titles from the whole video', src)
        self.assertIn('_brief_dur', src)


if __name__ == '__main__':
    unittest.main()
